#!/bin/bash

# Reset database and migrations
python manage.py reset_db --yes

# Generate local app migrations and leave them on disk for this database's history.
python manage.py makemigrations
python manage.py migrate

# Collect static files
rm -rf collected_static/
yes yes | python manage.py collectstatic

# Populate game data
python manage.py populate_gamedata
