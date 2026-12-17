"""NOT EXECUTED — illustrative Airflow DAG sketch only.

Shows task ordering for the pipeline in src/hospital_flow. Requires an
Airflow deployment to run; the portfolio project itself runs via CLI/CI.
"""
# from airflow import DAG
# from airflow.operators.bash import BashOperator
# with DAG("hospital_flow_report_factory", schedule="@hourly", catchup=False) as dag:
#     generate = BashOperator(task_id="generate_synthetic_events",
#                             bash_command="python -m hospital_flow --days 1")
#     # bronze -> silver -> gold -> dq gates -> report, failing the run on DQ 'fail'
