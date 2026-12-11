CREATE TABLE removal_orders (
    record_id TEXT PRIMARY KEY CHECK (length(trim(record_id)) BETWEEN 1 AND 64),
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    "status" TEXT CHECK ("status" IN ('opened', 'confirmed')) NOT NULL,
    "candidate_routes" TEXT NOT NULL CHECK(json_valid(candidate_routes)),
    "roster" TEXT NOT NULL CHECK(json_valid(roster)),
    "roster_size" INTEGER NOT NULL CHECK ("roster_size" >= 1),
    "analysis" TEXT NOT NULL CHECK(json_valid(analysis)),
    "recommended_route_id" TEXT NOT NULL REFERENCES routes(record_id),
    "removed_route_id" TEXT REFERENCES routes(record_id),
    "removed_snapshot" TEXT CHECK (removed_snapshot IS NULL OR json_valid(removed_snapshot))
);
CREATE INDEX removal_orders_by_status
    ON removal_orders ("status", record_id);
