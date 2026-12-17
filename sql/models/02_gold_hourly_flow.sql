-- dbt-style model (illustrative, not executed by the core pipeline).
-- Gold: hourly arrivals vs outflow for net-flow pressure monitoring.
select
    substr(event_time, 1, 13) || ':00' as hour,
    sum(event_type = 'arrival')   as arrivals,
    sum(event_type = 'discharge') as discharges,
    sum(event_type = 'transfer')  as transfers,
    sum(event_type = 'arrival') - sum(event_type = 'discharge')
        - sum(event_type = 'transfer') as net_flow
from {{ ref('silver_events') }}
where event_type in ('arrival', 'discharge', 'transfer')
group by 1
