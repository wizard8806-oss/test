WITH RECURSIVE
args AS (
    SELECT CAST(? AS SIGNED) AS id, CAST(? AS SIGNED) AS pump,
           CAST(? AS SIGNED) AS shift_min
),
window_30 AS (
    SELECT a.episode_id, IF(pump = 0, a.drive, pump) AS drive,
           a.started_ms + (shift_min - 15) * 60000 AS lo_ms
    FROM oshsky_phone_test_only.alarm a JOIN args ON a.episode_id = args.id
    WHERE pump BETWEEN 0 AND 4 AND (pump > 0 OR a.drive > 0) AND shift_min BETWEEN -1440 AND 1440
    UNION ALL
    SELECT 0, pump, CAST(UNIX_TIMESTAMP(CURRENT_TIMESTAMP(3)) * 1000 AS SIGNED) + (shift_min - 30) * 60000
    FROM args WHERE id = 0 AND pump BETWEEN 1 AND 4 AND shift_min BETWEEN -1440 AND 0
),
slots (slot_no) AS (
    SELECT 0 UNION ALL SELECT slot_no + 1 FROM slots WHERE slot_no < 29
),
points AS (
    SELECT (r.observed_ms - w.lo_ms) DIV 60000 AS slot_no, r.observed_ms,
           r.hz, r.amps, r.pressure_bar, r.accepted_bar, r.run_id,
           (r.observed_ms - w.lo_ms) MOD 60000 AS within_ms,
           LAG(r.observed_ms) OVER ordered AS prev_ms,
           LAG(r.run_id) OVER ordered AS prev_run
    FROM window_30 w JOIN oshsky_phone_test_only.reading r
      ON r.drive = w.drive AND r.observed_ms >= w.lo_ms AND r.observed_ms < w.lo_ms + 1800000
    WINDOW ordered AS (ORDER BY r.observed_ms, r.run_id, r.seq)
),
stats AS (
    SELECT slot_no, COUNT(*) AS n, MIN(observed_ms) AS first_ms, MAX(observed_ms) AS last_ms,
           COUNT(DISTINCT (within_ms DIV 1000)) AS seconds_seen,
           MAX(IF(within_ms > 0, observed_ms - prev_ms, 0)) AS max_gap_ms,
           MAX(run_id <> prev_run) AS restarted,
           IF(COUNT(hz) = COUNT(*), MIN(hz), NULL) AS low_hz,
           IF(COUNT(hz) = COUNT(*), MAX(hz), NULL) AS high_hz,
           IF(COUNT(amps) = COUNT(*), MAX(amps), NULL) AS high_amps,
           IF(COUNT(pressure_bar) = COUNT(*), MIN(pressure_bar), NULL) AS low_bar,
           IF(COUNT(pressure_bar) = COUNT(*), MAX(pressure_bar), NULL) AS high_bar,
           IF(COUNT(accepted_bar) = COUNT(*), MIN(accepted_bar), NULL) AS low_sp,
           IF(COUNT(accepted_bar) = COUNT(*), MAX(accepted_bar), NULL) AS high_sp
    FROM points GROUP BY slot_no
),
bins AS (
    SELECT w.episode_id, w.drive, s.slot_no, w.lo_ms + s.slot_no * 60000 AS from_ms
    FROM window_30 w CROSS JOIN slots s
),
coverage AS (
    SELECT b.*, t.n, t.seconds_seen, t.first_ms, t.last_ms, t.low_hz, t.high_hz, t.high_amps,
           t.low_bar, t.high_bar, t.low_sp, t.high_sp,
           CASE WHEN t.n IS NULL THEN 'EMPTY'
                WHEN t.restarted THEN 'RESTART'
                WHEN t.first_ms - b.from_ms >= 15000 OR b.from_ms + 60000 - t.last_ms >= 15000
                     OR t.max_gap_ms >= 15000 THEN 'GAP'
                ELSE 'OK' END AS timeline
    FROM bins b LEFT JOIN stats t ON t.slot_no = b.slot_no
)
SELECT episode_id, drive, slot_no, from_ms, from_ms + 60000 AS until_ms,
       COALESCE(n, 0) AS sample_count, first_ms, last_ms,
       CASE WHEN timeline = 'OK' AND seconds_seen < 60 THEN 'PARTIAL' ELSE timeline END AS timeline,
       IF(timeline = 'OK', low_hz, NULL) AS low_hz,
       IF(timeline = 'OK', high_hz, NULL) AS high_hz,
       IF(timeline = 'OK', high_amps, NULL) AS high_amps,
       IF(timeline = 'OK', low_bar, NULL) AS low_bar,
       IF(timeline = 'OK', high_bar, NULL) AS high_bar,
       IF(timeline = 'OK', low_sp, NULL) AS low_sp,
       IF(timeline = 'OK', high_sp, NULL) AS high_sp,
       timeline = 'OK' AND high_hz IS NOT NULL AS has_hz,
       timeline = 'OK' AND high_amps IS NOT NULL AS has_amps,
       timeline = 'OK' AND high_bar IS NOT NULL AS has_pressure,
       timeline = 'OK' AND high_sp IS NOT NULL AS has_sp
FROM coverage ORDER BY slot_no;
