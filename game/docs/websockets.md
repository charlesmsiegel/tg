# Live scene WebSocket

This page is the reference for the live scene chat: the WebSocket endpoint, the
message protocol between the browser and `game.consumers.SceneChatConsumer`, the group
events that scene actions broadcast, and the client script that drives the page. Read
it before changing the consumer, `game/scene_chat.py`, the scene templates the socket
swaps, or `scene-chat.js`. The architecture (ASGI server, channel layers, deployment
constraints) is in [scenes and real-time](../../docs/architecture/scenes-and-realtime.md).

## Stack

| Layer | Where | What it does |
|-------|-------|--------------|
| ASGI application | [`tg/asgi.py`](../../tg/asgi.py) (`ASGI_APPLICATION = "tg.asgi.application"`) | `ProtocolTypeRouter`: HTTP to Django, WebSocket to `AllowedHostsOriginValidator(AuthMiddlewareStack(URLRouter(game.routing.websocket_urlpatterns)))` |
| Routing | [`game/routing.py`](../routing.py) | `ws/scene/(?P<scene_id>\d+)/$` → `SceneChatConsumer.as_asgi()` |
| Consumer | [`game/consumers.py`](../consumers.py) | `SceneChatConsumer(ScopedWebsocketConsumer)` |
| Posting and events | [`game/scene_chat.py`](../scene_chat.py) | `can_post`, `create_post`, `broadcast`, `group_name`, `post_cursor` |
| Channel layer | `CHANNEL_LAYERS` in [`development.py`](../../tg/settings/development.py) and [`production.py`](../../tg/settings/production.py) | `InMemoryChannelLayer` in development and `channels_redis.core.RedisChannelLayer` on `REDIS_URL` in production |
| Client | `htmx` with the `ws` extension, and [`game/static/game/js/scene-chat.js`](../static/game/js/scene-chat.js) | Connects, sends posts, swaps the server's HTML |

`AuthMiddlewareStack` puts the session user in `scope["user"]`; the origin validator
refuses connections from hosts outside `ALLOWED_HOSTS`. The in-memory layer only
delivers events within one process, so a multi-process deployment needs Redis.

## Connecting

The scene page (`game/scene/detail.html`) sets `live` when the scene is open and the
latest window is shown. It then loads the `ws` extension and connects:

```html
<div id="scene-live" data-scene-live hx-ext="ws"
     ws-connect="/ws/scene/{{ object.pk }}/?v=2" data-ws-state="connecting">
```

`ScopedWebsocketConsumer.websocket_connect()` requires an explicit `True` from
`authorize_connection()` before passing the event to Channels and allowing group
subscription. `SceneChatConsumer.authorize_connection()` reads the scene ID and
checks the protocol version and scene visibility.

1. A version other than `v=2` gets close code `4400`.
2. A missing or hidden scene gets close code `4403`. Anonymous users can connect
   to `PUBLIC` scenes.
3. After authorization, `SceneChatConsumer.connect()` joins `scene_<id>` and accepts.

For a rejection, the scoped consumer accepts and sends the close code before
ending the connection. The `ws` extension retries a failed handshake (`1006`),
so the application close code prevents those retries.

| Close code | Constant | Meaning | Client text |
|------------|----------|---------|-------------|
| `1000` | `CLOSE_NORMAL` | The scene was closed | "Live updates have ended." |
| `4400` | `CLOSE_OUTDATED` | Wrong protocol version | "This page is out of date. Reload it to keep chatting." |
| `4403` | `CLOSE_DENIED` | The viewer cannot read the scene (on connect or later) | "Live updates are unavailable. Reload the page." |

## Client messages

The client sends JSON text frames. The consumer rejects binary frames, frames larger
than `DATA_UPLOAD_MAX_MEMORY_SIZE` (5 MB in `tg/settings/base.py`), invalid JSON and
non-object JSON with an error notice.

### `post`

Sent by the composer form (`<form id="post-form" ws-send hx-vals='{"action":
"post"}'>`), so the frame carries the form fields:

```json
{"action": "post", "character": "12", "display_name": "", "message": "Hello /roll 5"}
```

Only string values of `character`, `display_name` and `message` are read.
`SceneChatConsumer.submit` then follows the same path as the HTTP action
`game:scene_post`:

1. Refuses a finished scene ("This scene is closed.") and a user who fails
   `scene_chat.can_post` ("You can only post as your own characters in this scene.").
2. Validates `game.forms.PostForm(data=fields, user=user, scene=scene)`.
3. Calls `scene_chat.create_post(scene, form)` in a transaction.

The reply to the sender is:

- on success, a fresh `_post_message_fields.html` (clearing the text box) plus an
  empty or informational notice. The post itself reaches the sender, like everyone
  else, through the `scene.post` broadcast. A `@storyteller` message has no post, so
  the notice says "Message sent to the storyteller.";
- on failure, an error notice only, so the typed text stays in the box.

`scene-chat.js` removes `csrfmiddlewaretoken` from the frame; the token exists for the
HTTP fallback.

### `sync`

Sent by `scene-chat.js` on reconnect and while checking for missed broadcasts.
The `after` cursor is the latest displayed post unless a known gap needs repair.
In that case it stays at the last post before the gap.

```json
{"action": "sync", "after": 431}
```

`after` must be a JSON number (a string is an error). A nonempty reply carries the
posts after that id (`selectors.scene_posts_after`, up to 100) and repeats the
requested cursor on its wrapper as `data-scene-sync-after`. An empty result sends
no frame. If more than 100 posts were missed, the consumer sends an informational
notice with a "Reload the scene" link and no sync acknowledgment.

Any other `action` gets "Unknown action.". An unexpected exception is logged and
answered with "Could not process message.".

## Group events

Actions announce committed changes with `scene_chat.broadcast(scene_id, event_type,
**data)`. It registers a `transaction.on_commit` callback that calls `group_send` on the
channel layer, so no event describes a row that may still roll back. A channel-layer
failure is caught and logged with its traceback on the `game.scene_chat` logger (so it
reaches the `game` log handlers in every environment) without failing the action.

Events carry ids. For each event, `visible_scene()` fetches the scene with the
`filter_scenes()` audience filter in the same query. Scene visibility, cast membership
and chronicle roles are checked fresh for the connected viewer. Each consumer renders
its own reply and closes with `4403` if the viewer has lost access.

| Event type | Sent by | Data | Consumer method | Sends |
|------------|---------|------|-----------------|-------|
| `scene.post` | `scene_chat.create_post` (HTTP and socket posts) | `post_id`, `previous_post_id` | `scene_post` | `ws/_posts.html` with the post, appended to `#posts-container` |
| `scene.characters` | `actions.SceneAddCharacterView` | `character_id` | `scene_characters` | A "<name> joined the scene." notice and the refreshed `_cast.html`; for signed-in viewers of an open scene, the refreshed add-character select and, for the character's owner, the post-as select |
| `scene.closed` | `actions.SceneCloseView` | none | `scene_closed` | `ws/_closed.html` (replaces the composer, clears the cover actions, sets the badge to "Closed") and a notice, then closes with `1000` |

Channels maps a type such as `scene.post` to the method `scene_post`.
The predecessor id is the immediately preceding post in that scene, or `0` for its
first post. Other scenes can use intervening ids. The consumer calculates the
predecessor for events from older workers that omit it.

### Read markers on delivery

`render_posts` (used by `scene.post` and `sync`) calls
`UserSceneReadStatus.objects.mark_read(scene, viewer_id, posts[-1],
shown_from=posts[0])` for a signed-in viewer. The marker moves to the newest delivered
post unless unread posts before the delivered ones have not been loaded on the page.
See [scenes](scenes.md#read-markers).

## Server-rendered fragments

Every reply is HTML whose top-level elements carry `hx-swap-oob`, which the `ws`
extension swaps into the page by id. Keep these ids stable (the comment at the top of
`detail.html` lists them):

| Template | Target |
|----------|--------|
| `game/scene/ws/_posts.html` | `beforeend:#posts-container`. The wrapper carries `data-scene-previous-post-id` for a broadcast or `data-scene-sync-after` for a nonempty sync reply. |
| `game/scene/ws/_notice.html` | `#scene-chat-notice` (inner HTML; empty clears it) |
| `game/scene/ws/_closed.html` | `#scene-actions`, `#scene-cover-actions`, `#scene-live-badge` |
| `game/scene/_post_message_fields.html` | `#post-message-fields` |
| `game/scene/_cast.html` | `#scene-cast` |
| `game/scene/_post_character_field.html`, `_add_character_field.html` | The post-as and add-character selects |

The same partials render the full page, so a live update and a reload show the same
markup.

## The client script

`scene-chat.js` is loaded on the scene page through `component_scripts` and never builds
markup. It:

- shows the connection state in `#connection-status` from the `htmx:wsConnecting`,
  `wsOpen` and `wsClose` events, using the close-code texts above;
- sends `sync` on every `htmx:wsOpen`, when the document becomes visible, and
  every 30 seconds while the document is visible and the socket is open. This
  recovers the latest missed broadcast even if no newer one arrives;
- posts the form over plain HTTP (`form.submit()` to `game:scene_post`) while the socket
  is down, instead of queueing the message;
- disables the Post button until the reply containing the notice region arrives;
- uses each broadcast's predecessor id to detect a gap. If the predecessor is
  ahead of the displayed cursor, the client keeps the broadcast on screen and
  requests `sync` from a separate repair cursor before the gap. That cursor survives
  reconnects. It clears once a sync reply starts at or before the repair cursor and
  reaches the highest broadcast received during the repair;
- drops a post already on the page and inserts out-of-order posts by id
  (`htmx:oobBeforeSwap`), since a `sync` reply and a broadcast can carry the same post;
- groups consecutive posts by the same speaker into one turn (`is-cont`) after each
  swap, restarting at the unread divider;
- scrolls to the newest post or the unread divider on load;
- loads "Show earlier posts" in place only if the response has
  `TG-Fragment: scene-posts`, and otherwise navigates to the link;
- submits on Enter (Shift+Enter inserts a newline).

## Testing

A successful post's composer reply and its group broadcast are separate frames. A quiet
interval after the reply does not prove the broadcast has finished rendering. The socket
harness uses `receive_until` when a test requires a roll frame, with a bounded deadline
and unchanged per-viewer HTML assertions. A regression deliberately delays rendering past
the old 0.3-second quiet window. `drain` remains useful when observing an idle connection.


| Path | Covers |
|------|--------|
| `game/tests/consumers/test_scene_chat_socket.py` | Connect and close codes, posting, `sync`, group events |
| `game/tests/consumers/test_consumers.py` | Socket authorization and quote straightening |
| `game/tests/consumers/test_scene_socket_rolls_and_reads.py` | Roll strips and read markers over the socket |
| `game/tests/test_scene_chat.py` | `scene_chat`, post windows, broadcasts from the HTTP actions, the live page |
| `game/tests/browser/test_scene_chat.py` | A real browser against Daphne in a child process; skipped without the `playwright` package or a Chromium binary |

## See also

- [Scenes and real-time](../../docs/architecture/scenes-and-realtime.md)
- [Scenes](scenes.md)
- [game templates](templates.md)
- [Access and selectors](access-and-selectors.md)
- [Deployment](../../docs/operations/deployment.md)
