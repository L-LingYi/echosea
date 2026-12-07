-- EchoSea v2.6.0: ACT-R 间隔重现记忆激活时间戳
ALTER TABLE memory_episodes
    ADD COLUMN IF NOT EXISTS recall_timestamps JSONB NOT NULL DEFAULT '[]'::jsonb;
