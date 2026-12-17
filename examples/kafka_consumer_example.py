"""NOT EXECUTED — illustrative Kafka consumer sketch only.

In a streaming version, flow events would land on a topic keyed by unit,
be validated against the same data contract (contracts.validate_event),
and be written to bronze with a 2-hour allowed-lateness watermark before
silver/gold aggregation. No broker is contacted by this project.
"""
