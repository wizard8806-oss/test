-- One request per viewer. No shared selection file or changes to history.
-- Parameters: episode ID, displayed drive, cursor (epoch ms or NULL), half width (ms).
WITH selection AS (
 SELECT CAST(? AS SIGNED) AS episode_id, CAST(? AS SIGNED) AS pump,
        CAST(? AS SIGNED) AS cursor_ms, CAST(? AS SIGNED) AS span_ms
), episode AS (
 SELECT f.episode_id, f.drive AS source_drive, f.kind, f.fault_code,
        f.started_ms, f.cleared_ms, f.acknowledged_ms, s.pump,
        COALESCE(s.cursor_ms, f.started_ms) AS target_ms, s.span_ms
 FROM oshsky_phone_test_only.feed f JOIN selection s ON s.episode_id=f.episode_id
 WHERE s.pump BETWEEN 1 AND 4 AND s.span_ms IN (60000,900000)
), series AS (
 SELECT e.*, r.run_id,r.seq,r.observed_ms,r.hz,r.amps,r.pressure_bar,r.accepted_bar,
        LAG(r.observed_ms) OVER w AS prev_ms,
        LAG(r.run_id) OVER w AS prev_run, LAG(r.seq) OVER w AS prev_seq,
        ROW_NUMBER() OVER (ORDER BY ABS(r.observed_ms-e.target_ms),r.observed_ms,r.run_id,r.seq) AS proximity
 FROM episode e LEFT JOIN oshsky_phone_test_only.reading r
 ON r.drive=e.pump AND r.observed_ms BETWEEN e.started_ms-e.span_ms AND e.started_ms+e.span_ms
 WINDOW w AS (ORDER BY r.observed_ms,r.run_id,r.seq)
)
SELECT episode_id,source_drive,kind,fault_code,started_ms,cleared_ms,acknowledged_ms,
       pump,run_id,seq,observed_ms,hz,amps,pressure_bar,accepted_bar,
       observed_ms-prev_ms AS interval_ms,
       CASE WHEN observed_ms IS NULL THEN 'EMPTY'
            WHEN prev_ms IS NULL THEN 'FIRST'
            WHEN prev_run<>run_id THEN 'RESTART'
            WHEN observed_ms<=prev_ms THEN 'CLOCK'
            WHEN observed_ms-prev_ms>=2000 THEN 'TIME'
            WHEN seq<>prev_seq+1 THEN 'SEQ'
            ELSE 'CONTINUE' END AS segment,
       target_ms AS cursor_ms,
       CASE WHEN observed_ms=target_ms THEN 1 ELSE 0 END AS exact_cursor,
       SUM(CASE WHEN observed_ms=target_ms THEN 1 ELSE 0 END) OVER () AS matches_at_cursor,
       CASE WHEN proximity=1 AND observed_ms IS NOT NULL THEN 1 ELSE 0 END AS nearest
FROM series ORDER BY observed_ms,run_id,seq;
