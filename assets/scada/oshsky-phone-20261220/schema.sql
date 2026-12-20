-- MySQL 8.0.40, new isolated TEST_ONLY instance. Stop on the first error.
CREATE DATABASE oshsky_phone_test_only;
CREATE ROLE 'oshsky_lab_publish', 'oshsky_lab_view';

CREATE TABLE oshsky_phone_test_only.alarm (
    episode_id BIGINT PRIMARY KEY,
    drive TINYINT NOT NULL,
    kind ENUM('NO_REPLY','FAULT','PRESSURE','PLC_STALE','SERVICE') NOT NULL,
    fault_code INT UNSIGNED,
    started_ms BIGINT NOT NULL,
    CHECK (episode_id > 0 AND started_ms > 0),
    CHECK ((drive BETWEEN 1 AND 4 AND kind = 'FAULT' AND fault_code IS NOT NULL AND fault_code > 0)
        OR (drive BETWEEN 1 AND 4 AND kind = 'NO_REPLY' AND fault_code IS NULL)
        OR (drive = 0 AND kind IN ('PRESSURE','PLC_STALE','SERVICE') AND fault_code IS NULL)),
    UNIQUE (episode_id, started_ms),
    INDEX (started_ms, episode_id)
) ENGINE=InnoDB;

-- ACK and CLEAR are independent facts from LAB_A. Their delivery order may differ.
CREATE TABLE oshsky_phone_test_only.alarm_step (
    episode_id BIGINT NOT NULL,
    started_ms BIGINT NOT NULL,
    step ENUM('ACK','CLEAR') NOT NULL,
    at_ms BIGINT NOT NULL,
    PRIMARY KEY (episode_id, step),
    FOREIGN KEY (episode_id, started_ms)
        REFERENCES oshsky_phone_test_only.alarm (episode_id, started_ms),
    CHECK (step IN ('ACK','CLEAR') AND at_ms >= started_ms)
) ENGINE=InnoDB;

-- One four-row INSERT per coherent sample. NULL means missing or invalid.
CREATE TABLE oshsky_phone_test_only.reading (
    run_id BIGINT NOT NULL,
    seq BIGINT NOT NULL,
    drive TINYINT NOT NULL,
    observed_ms BIGINT NOT NULL,
    hz DECIMAL(10,3),
    amps DECIMAL(10,3),
    pressure_bar DECIMAL(10,3),
    accepted_bar DECIMAL(10,3),
    PRIMARY KEY (run_id, seq, drive),
    CHECK (run_id > 0 AND seq >= 0 AND drive BETWEEN 1 AND 4 AND observed_ms > 0),
    INDEX (drive, observed_ms)
) ENGINE=InnoDB;

CREATE SQL SECURITY INVOKER VIEW oshsky_phone_test_only.feed AS
SELECT a.episode_id, a.drive, a.kind, a.fault_code, a.started_ms,
       c.at_ms AS cleared_ms, k.at_ms AS acknowledged_ms,
       c.at_ms - a.started_ms AS duration_ms
FROM oshsky_phone_test_only.alarm a
LEFT JOIN oshsky_phone_test_only.alarm_step c
    ON c.episode_id = a.episode_id AND c.step = 'CLEAR'
LEFT JOIN oshsky_phone_test_only.alarm_step k
    ON k.episode_id = a.episode_id AND k.step = 'ACK';

GRANT INSERT ON oshsky_phone_test_only.alarm TO 'oshsky_lab_publish';
GRANT INSERT ON oshsky_phone_test_only.alarm_step TO 'oshsky_lab_publish';
GRANT INSERT ON oshsky_phone_test_only.reading TO 'oshsky_lab_publish';
GRANT SELECT ON oshsky_phone_test_only.alarm TO 'oshsky_lab_view';
GRANT SELECT ON oshsky_phone_test_only.alarm_step TO 'oshsky_lab_view';
GRANT SELECT ON oshsky_phone_test_only.reading TO 'oshsky_lab_view';
GRANT SELECT ON oshsky_phone_test_only.feed TO 'oshsky_lab_view';
