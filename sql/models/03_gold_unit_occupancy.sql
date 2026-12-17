-- dbt-style model (illustrative, not executed by the core pipeline).
-- Gold: unit occupancy / boarding marts feeding the decision report.
select
    unit,
    count(*)                                   as snapshots,
    avg(1.0 * occupied / capacity)             as avg_occupancy_rate,
    max(1.0 * occupied / capacity)             as peak_occupancy_rate,
    avg(available)                             as avg_available_beds
from {{ ref('silver_events') }}
where event_type = 'bed_state' and capacity > 0
group by unit
