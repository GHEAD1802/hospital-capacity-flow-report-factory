-- dbt-style model (illustrative; the executed pipeline is Python + SQLite).
-- Silver: contract-valid, de-duplicated events with late flags.
-- {{ config(materialized='table') }}
select
    event_id, event_type, patient_id, unit, event_time, ingest_time,
    case when (julianday(ingest_time) - julianday(event_time)) * 1440 > 120
         then 1 else 0 end as is_late,
    triage_category, wait_minutes, boarding_minutes
from {{ ref('bronze_events') }}
where event_id not in (select event_id from {{ ref('contract_violations') }})
qualify row_number() over (partition by event_id order by ingest_time) = 1
