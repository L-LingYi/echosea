-- EchoSea v2.2.2+ idempotent database governance & affective memory migration
-- 1. Drop duplicate PipelineTrace index (idx_pipeline_traces_req_id already covers (request_id, created_at ASC))
DROP INDEX IF EXISTS ix_pipeline_traces_req;

-- 2. Emotion-Attended Stateful Memory (EASM) columns on memory_episodes
ALTER TABLE memory_episodes
    ADD COLUMN IF NOT EXISTS emotion_valence DOUBLE PRECISION NOT NULL DEFAULT 0.0;
ALTER TABLE memory_episodes
    ADD COLUMN IF NOT EXISTS emotional_salience DOUBLE PRECISION NOT NULL DEFAULT 0.0;

-- 3. Optional pgvector HNSW index for memory_episodes once row count grows beyond ~500-1000 rows:
-- CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_memory_episodes_embedding_hnsw
--     ON memory_episodes USING hnsw (embedding vector_cosine_ops)
--     WITH (m = 16, ef_construction = 64);
