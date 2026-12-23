FROM python:3.12.16-slim

# Show log lines at once, and do not write .pyc files that the app user could not save anyway.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /srv

# Installed before the code is copied, so a code change does not install everything again.
COPY requirements.txt .
RUN pip install --no-cache-dir --root-user-action=ignore -r requirements.txt

COPY alembic.ini .
COPY migrations migrations
COPY app app

# The files above belong to root, so the application cannot change its own code.
RUN useradd --system --no-create-home app
USER app

EXPOSE 8000

# The list form starts Uvicorn without a shell, so it receives the stop signal itself.
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
