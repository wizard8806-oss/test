WITH args AS (
    SELECT CAST(? AS SIGNED) AS pump, CAST(? AS SIGNED) AS state_filter,
           CAST(? AS SIGNED) AS before_ms, CAST(? AS SIGNED) AS before_id,
           CAST(? AS SIGNED) AS since_ms, CAST(? AS SIGNED) AS until_ms
)
SELECT f.episode_id, f.drive, f.kind, f.fault_code, f.started_ms,
       f.cleared_ms, f.acknowledged_ms, f.duration_ms,
       f.cleared_ms IS NOT NULL AS is_cleared, f.acknowledged_ms IS NOT NULL AS is_ack
FROM oshsky_phone_test_only.feed f CROSS JOIN args a
WHERE (a.pump = 0 OR f.drive = a.pump)
  AND (a.state_filter = 0 OR (a.state_filter = 1 AND f.cleared_ms IS NULL)
       OR (a.state_filter = 2 AND f.cleared_ms IS NOT NULL))
  AND (a.before_ms = 0 OR (f.started_ms, f.episode_id) < (a.before_ms, a.before_id))
  AND f.started_ms >= a.since_ms AND (a.until_ms = 0 OR f.started_ms < a.until_ms)
ORDER BY f.started_ms DESC, f.episode_id DESC
LIMIT 30;
