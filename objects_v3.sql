CREATE TABLE objects (
    id INTEGER PRIMARY KEY CHECK(id > 0),
    type_id INTEGER NOT NULL REFERENCES object_types(id) ON DELETE RESTRICT,
    external_id TEXT UNIQUE CHECK(external_id IS NULL OR length(external_id) BETWEEN 1 AND 256),
    latitude REAL NOT NULL CHECK(latitude BETWEEN -90 AND 90),
    longitude REAL NOT NULL CHECK(longitude BETWEEN -180 AND 180),
    location_accuracy_m REAL CHECK(location_accuracy_m BETWEEN 0 AND 1.7976931348623157e308),
    location_source TEXT NOT NULL DEFAULT 'unknown' CHECK(length(location_source) BETWEEN 1 AND 128),
    address TEXT CHECK(address IS NULL OR length(address) BETWEEN 1 AND 4096),
    status INTEGER NOT NULL DEFAULT 1 CHECK(status IN (0,1,2)),
    last_damage TEXT CHECK(last_damage IS NULL OR length(last_damage) BETWEEN 1 AND 4096),
    first_captured_at TEXT,
    last_captured_at TEXT,
    last_observation_id INTEGER,
    created_at TEXT NOT NULL CHECK(length(created_at)=27 AND substr(created_at,27)='Z'),
    updated_at TEXT NOT NULL CHECK(length(updated_at)=27 AND substr(updated_at,27)='Z'),
    FOREIGN KEY(id,last_observation_id) REFERENCES observations(object_id,id) ON DELETE RESTRICT,
    CHECK(status <> 0 OR last_damage IS NULL),
    CHECK((last_observation_id IS NULL AND first_captured_at IS NULL AND last_captured_at IS NULL AND status=1 AND last_damage IS NULL)
       OR (last_observation_id IS NOT NULL AND first_captured_at IS NOT NULL AND last_captured_at IS NOT NULL
           AND length(first_captured_at)=27 AND substr(first_captured_at,27)='Z'
           AND length(last_captured_at)=27 AND substr(last_captured_at,27)='Z'
           AND first_captured_at <= last_captured_at))
) STRICT
