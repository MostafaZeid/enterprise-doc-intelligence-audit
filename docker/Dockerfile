FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app
COPY pyproject.toml ./
COPY src ./src
COPY frontend ./frontend
RUN python -c "import tomllib, subprocess; deps=tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']; subprocess.check_call(['pip','install','--no-cache-dir',*deps])"
EXPOSE 8011
CMD ["uvicorn", "src.gateway.app:app", "--host", "0.0.0.0", "--port", "8011"]
