WITH args AS (
    SELECT CAST(? AS SIGNED) AS pump, CAST(? AS SIGNED) AS from_ms
)
SELECT r.observed_ms, r.drive, r.run_id, r.seq, r.hz, r.amps, r.pressure_bar, r.accepted_bar,
       r.hz IS NOT NULL AS has_hz, r.amps IS NOT NULL AS has_amps,
       r.pressure_bar IS NOT NULL AS has_pressure, r.accepted_bar IS NOT NULL AS has_sp
FROM oshsky_phone_test_only.reading r JOIN args a
  ON r.drive = a.pump AND r.observed_ms >= a.from_ms AND r.observed_ms < a.from_ms + 60000
ORDER BY r.observed_ms, r.run_id, r.seq;
