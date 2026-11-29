# Code Doctor allowlist

Keep both security rules enabled. Match an exception by its doctor, rule, source
file, scope and expression before excluding it from actionable findings.
Reassess the result if its source or behavior changes.

| Doctor and rule | Source and scope | Expression | Reason |
|-----------------|------------------|------------|--------|
| Django Code Doctor `open_redirect` | [`game/views.py`](../../game/views.py), `XPSpendingRequestCreateView.post` | `return redirect(request.path)` | A successful post returns to the matched local XP form URL. The request path excludes query parameters. The [XP round-trip test](../../game/tests/views/test_xp_spend.py) posts with a `next` destination and checks the redirect back to the form. |
| Python Code Doctor `hardcoded_secret` | [`core/tests/views/test_home.py`](../../core/tests/views/test_home.py), `NewUserTest.test_create_account` | Literal assignment to `password` | The browser test creates a fixture account through its local test server and uses the same credential in that test's login form. The account lives in the disposable Django test database. |
