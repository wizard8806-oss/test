WITH args AS (
    SELECT CAST(? AS SIGNED) AS pump, CAST(? AS SIGNED) AS from_ms
),
points AS (
    SELECT r.*,
           LAG(r.run_id) OVER stamp AS previous_run,
           LAG(r.seq) OVER stamp AS previous_seq,
           LAG(r.observed_ms) OVER stamp AS previous_ms
    FROM oshsky_phone_test_only.reading r JOIN args a
      ON r.drive = a.pump AND r.observed_ms >= a.from_ms AND r.observed_ms < a.from_ms + 1800000
    WINDOW stamp AS (ORDER BY r.observed_ms, r.run_id, r.seq)
)
SELECT observed_ms, drive, run_id, seq, hz, amps, pressure_bar, accepted_bar,
       hz IS NOT NULL AS has_hz, amps IS NOT NULL AS has_amps,
       pressure_bar IS NOT NULL AS has_pressure, accepted_bar IS NOT NULL AS has_sp,
       CASE WHEN previous_ms IS NULL THEN 'FIRST'
            WHEN previous_run <> run_id THEN 'RESTART'
            WHEN observed_ms <= previous_ms THEN 'CLOCK'
            WHEN observed_ms - previous_ms >= 15000 THEN 'TIME'
            WHEN seq - previous_seq <> 1 THEN 'SEQ'
            WHEN observed_ms - previous_ms >= 2000 THEN 'TIME'
            ELSE 'CONTINUE' END AS segment
FROM points ORDER BY observed_ms, run_id, seq;
