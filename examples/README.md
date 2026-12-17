# Optional examples — NOT executed

These files sketch how the same design maps to common production tools.
They are **illustrative only**: the runnable project is Python stdlib +
SQLite, and nothing in this folder is imported, run, or required by the
core pipeline, tests, or CI. No claim is made that these were run against
a real Airflow/Kafka/Spark/dbt deployment.

- `airflow_dag_example.py` — orchestration sketch (generate → bronze → silver → gold → report)
- `kafka_consumer_example.py` — streaming ingestion sketch with watermarking
- `pyspark_transform_example.py` — silver/gold transform sketch at larger scale
- `../sql/models/` — dbt-style SQL models mirroring the SQLite gold marts
