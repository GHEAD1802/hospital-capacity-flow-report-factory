FROM python:3.12-slim
WORKDIR /app
COPY . .
ENV PYTHONPATH=/app/src
# Synthetic data only. Generates a local SQLite DB + HTML/Markdown reports.
CMD ["python", "-m", "hospital_flow", "--days", "30", "--seed", "42", "--output-dir", "outputs/run"]
