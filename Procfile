web: python init_db.py && gunicorn --bind 0.0.0.0:$PORT --workers ${GUNICORN_WORKERS:-2} --threads 2 --timeout 120 --access-logfile - app:app
