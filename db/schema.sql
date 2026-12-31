-- Cấu trúc database theo mục 3 của docs/thiet-ke-tong-the.md

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS unaccent;   -- so khớp chữ không dấu

-- Chủ website và khóa quản trị (tạo bằng lệnh trên máy chủ) --------------
CREATE TABLE tenants (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text NOT NULL,
  status      text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended')),
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE admin_keys (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  key_hash    bytea NOT NULL UNIQUE,           -- SHA-256 của khóa ngẫu nhiên 256 bit
  key_prefix  text NOT NULL,                   -- vài ký tự đầu để nhận biết
  created_at  timestamptz NOT NULL DEFAULT now(),
  revoked_at  timestamptz
);

-- Site và nguồn dữ liệu --------------------------------------------------
CREATE TABLE sites (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id          uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  name               text NOT NULL,
  site_key           text NOT NULL UNIQUE,     -- công khai trên landing page
  allowed_origins    text[] NOT NULL DEFAULT '{}',
  status             text NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused')),
  fallback_message   text NOT NULL,            -- khi chưa có thông tin
  busy_message       text NOT NULL,            -- khi hệ thống gặp sự cố
  daily_limit        integer NOT NULL DEFAULT 300 CHECK (daily_limit > 0),
  daily_token_limit  bigint NOT NULL DEFAULT 3000000 CHECK (daily_token_limit > 0),
  log_retention_days integer NOT NULL DEFAULT 90 CHECK (log_retention_days BETWEEN 1 AND 365),
  active_version_id  uuid,
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE llm_credentials (                 -- tách riêng để hạn chế quyền đọc
  site_id         uuid PRIMARY KEY REFERENCES sites(id) ON DELETE CASCADE,
  provider        text NOT NULL,
  model           text NOT NULL,
  key_encrypted   bytea NOT NULL,              -- AES-256-GCM: nonce || ciphertext || tag
  key_version     text NOT NULL,               -- khóa mã hóa nào đã dùng
  key_last4       text NOT NULL,
  last_error_code text,
  last_error_at   timestamptz
);

CREATE TABLE sources (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  site_id         uuid NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
  spreadsheet_id  text NOT NULL,
  verify_code     text NOT NULL,               -- ngẫu nhiên 128 bit
  next_check_at   timestamptz NOT NULL DEFAULT now(),  -- bốn cột này: xem mục 7.2
  lost_at         timestamptz,                 -- lần đầu thấy sheet không còn hợp lệ
  lost_code       text,                        -- lý do, dùng mã lỗi ở mục 6.6
  blocked_at      timestamptz,                 -- có giá trị là đang ngừng dùng sheet
  created_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (site_id, spreadsheet_id),
  UNIQUE (id, site_id)
);
CREATE INDEX sources_check ON sources (next_check_at) WHERE blocked_at IS NULL;

CREATE TABLE tab_settings (                    -- chỉ có dòng khi chủ website sửa tay
  source_id   uuid NOT NULL,
  site_id     uuid NOT NULL,
  sheet_gid   bigint NOT NULL,
  kind        text NOT NULL CHECK (kind IN ('data','text','rules','ignore')),
  header_row  integer CHECK (header_row >= 1),
  PRIMARY KEY (source_id, sheet_gid),
  FOREIGN KEY (source_id, site_id) REFERENCES sources (id, site_id) ON DELETE CASCADE
);

-- Bản tri thức -----------------------------------------------------------
CREATE TABLE kb_versions (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  site_id            uuid NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
  status             text NOT NULL DEFAULT 'building'
                     CHECK (status IN ('building','held','active','retired','failed')),
  held_reason        text,                     -- EMPTY, ROWS_DROPPED, STRUCTURE_CHANGED
  embedding_model    text NOT NULL,
  input_fingerprint  bytea,                    -- xem mục 4.1 bước 3
  created_at         timestamptz NOT NULL DEFAULT now(),
  activated_at       timestamptz,
  retired_at         timestamptz,
  UNIQUE (id, site_id)
);
CREATE UNIQUE INDEX one_active_version ON kb_versions (site_id) WHERE status = 'active';
CREATE INDEX kb_versions_site ON kb_versions (site_id, created_at);

ALTER TABLE sites ADD FOREIGN KEY (active_version_id, id) REFERENCES kb_versions (id, site_id);

CREATE TABLE kb_tabs (                         -- mọi tab, kể cả tab bị bỏ qua
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  site_id        uuid NOT NULL,
  version_id     uuid NOT NULL,
  source_id      uuid NOT NULL,
  sheet_gid      bigint NOT NULL,
  kind           text NOT NULL CHECK (kind IN ('data','text','rules','ignore')),
  ignore_reason  text,
  name           text NOT NULL,                -- tên không dấu, dùng trong công cụ của LLM
  title          text NOT NULL,                -- tên tab gốc
  header_row     integer,
  columns        jsonb NOT NULL DEFAULT '[]',  -- [{key,label,type,units,values}]
  row_count      integer NOT NULL DEFAULT 0,
  FOREIGN KEY (version_id, site_id) REFERENCES kb_versions (id, site_id) ON DELETE CASCADE,
  FOREIGN KEY (source_id, site_id) REFERENCES sources (id, site_id) ON DELETE CASCADE,
  UNIQUE (version_id, name),
  UNIQUE (id, version_id)
);
CREATE INDEX kb_tabs_source ON kb_tabs (source_id);

CREATE TABLE kb_rows (                         -- từng dòng của tab 'data'
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  site_id     uuid NOT NULL,
  version_id  uuid NOT NULL,
  tab_id      uuid NOT NULL,
  row_number  integer NOT NULL,                -- số dòng trong sheet, để báo lỗi
  data        jsonb NOT NULL,                  -- giá trị đã chuẩn hóa, dùng để lọc
  display     jsonb NOT NULL,                  -- chữ gốc, cùng khóa với data
  FOREIGN KEY (version_id, site_id) REFERENCES kb_versions (id, site_id) ON DELETE CASCADE,
  FOREIGN KEY (tab_id, version_id) REFERENCES kb_tabs (id, version_id) ON DELETE CASCADE
);
CREATE INDEX kb_rows_tab ON kb_rows (tab_id);
CREATE INDEX kb_rows_version ON kb_rows (version_id);

CREATE TABLE kb_chunks (                       -- đoạn văn bản của tab 'data' và 'text'
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  site_id        uuid NOT NULL,
  version_id     uuid NOT NULL,
  tab_id         uuid NOT NULL,
  row_id         bigint REFERENCES kb_rows(id) ON DELETE CASCADE,  -- trống với tab 'text'
  content        text NOT NULL,
  content_plain  text NOT NULL,                -- chữ thường, bỏ dấu (xử lý ở code)
  content_hash   bytea NOT NULL,
  embedding      vector(1024) NOT NULL,
  FOREIGN KEY (version_id, site_id) REFERENCES kb_versions (id, site_id) ON DELETE CASCADE,
  FOREIGN KEY (tab_id, version_id) REFERENCES kb_tabs (id, version_id) ON DELETE CASCADE
);
CREATE INDEX kb_chunks_version ON kb_chunks (version_id);
CREATE INDEX kb_chunks_tab ON kb_chunks (tab_id);
CREATE INDEX kb_chunks_row ON kb_chunks (row_id);

CREATE TABLE kb_rules (                        -- mỗi dòng của tab 'rules' là một quy tắc
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  site_id     uuid NOT NULL,
  version_id  uuid NOT NULL,
  tab_id      uuid NOT NULL,
  position    integer NOT NULL,
  content     text NOT NULL,
  FOREIGN KEY (version_id, site_id) REFERENCES kb_versions (id, site_id) ON DELETE CASCADE,
  FOREIGN KEY (tab_id, version_id) REFERENCES kb_tabs (id, version_id) ON DELETE CASCADE
);
CREATE INDEX kb_rules_version ON kb_rules (version_id);
CREATE INDEX kb_rules_tab ON kb_rules (tab_id);

-- Nạp dữ liệu và lịch ----------------------------------------------------
CREATE TABLE ingest_jobs (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  site_id       uuid NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
  trigger       text NOT NULL CHECK (trigger IN ('manual','schedule')),
  force         boolean NOT NULL DEFAULT false,
  status        text NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued','running','succeeded','skipped','held','failed')),
  attempts      integer NOT NULL DEFAULT 0,
  heartbeat_at  timestamptz,
  version_id    uuid REFERENCES kb_versions(id) ON DELETE SET NULL,  -- ghi ngay khi tạo bản
  error_code    text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  finished_at   timestamptz,
  UNIQUE (id, site_id)
);
CREATE UNIQUE INDEX one_queued_job  ON ingest_jobs (site_id) WHERE status = 'queued';
CREATE UNIQUE INDEX one_running_job ON ingest_jobs (site_id) WHERE status = 'running';
CREATE INDEX ingest_jobs_site ON ingest_jobs (site_id, created_at);
CREATE INDEX ingest_jobs_version ON ingest_jobs (version_id);

CREATE TABLE ingest_issues (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id       uuid NOT NULL,
  site_id      uuid NOT NULL,
  severity     text NOT NULL CHECK (severity IN ('error','warning')),
  code         text NOT NULL,
  tab_title    text,
  row_number   integer,
  column_name  text,
  message      text NOT NULL,
  FOREIGN KEY (job_id, site_id) REFERENCES ingest_jobs (id, site_id) ON DELETE CASCADE
);
CREATE INDEX ingest_issues_job ON ingest_issues (job_id);

CREATE TABLE schedules (
  site_id           uuid PRIMARY KEY REFERENCES sites(id) ON DELETE CASCADE,
  enabled           boolean NOT NULL DEFAULT true,
  mode              text NOT NULL CHECK (mode IN ('interval','daily')),
  interval_minutes  integer CHECK (interval_minutes BETWEEN 15 AND 10080),
  daily_times       time[],
  timezone          text NOT NULL DEFAULT 'Asia/Ho_Chi_Minh',
  next_run_at       timestamptz,
  CHECK ((mode = 'interval' AND interval_minutes IS NOT NULL)
      OR (mode = 'daily' AND daily_times IS NOT NULL AND cardinality(daily_times) > 0)),
  CHECK (NOT enabled OR next_run_at IS NOT NULL)
);
CREATE INDEX schedules_due ON schedules (next_run_at) WHERE enabled;

-- Hỏi đáp ----------------------------------------------------------------
CREATE TABLE conversations (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  site_id          uuid NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
  created_at       timestamptz NOT NULL DEFAULT now(),
  last_message_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, site_id)
);
CREATE INDEX conversations_site ON conversations (site_id, last_message_at);

CREATE TABLE messages (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  site_id          uuid NOT NULL,
  conversation_id  uuid NOT NULL,
  role             text NOT NULL CHECK (role IN ('user','assistant')),
  content          text NOT NULL,              -- đã che số điện thoại và email
  outcome          text CHECK (outcome IN ('answered','no_info','clarify','off_topic',
                                           'smalltalk','check_failed','error')),
  error_code       text,
  trace            jsonb,                      -- lệnh tìm và mã nguồn đã dùng, không lưu nội dung
  input_tokens     integer,
  output_tokens    integer,
  latency_ms       integer,
  created_at       timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (conversation_id, site_id) REFERENCES conversations (id, site_id) ON DELETE CASCADE
);
CREATE INDEX messages_conversation ON messages (conversation_id, id);
CREATE INDEX messages_site_time ON messages (site_id, created_at);

CREATE TABLE rate_counters (
  bucket        text NOT NULL,                 -- vd: site:<id>:tokens, ip:<site>:<băm>
  window_start  timestamptz NOT NULL,
  hits          bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (bucket, window_start)
);

-- Tách biệt dữ liệu giữa các site (mục 3.5) --------------------------------
CREATE FUNCTION app_site() RETURNS uuid LANGUAGE sql STABLE AS
  $$ SELECT nullif(current_setting('app.site_id', true), '')::uuid $$;
CREATE FUNCTION app_tenant() RETURNS uuid LANGUAGE sql STABLE AS
  $$ SELECT nullif(current_setting('app.tenant_id', true), '')::uuid $$;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['llm_credentials','sources','tab_settings','kb_versions','kb_tabs',
    'kb_rows','kb_chunks','kb_rules','ingest_jobs','ingest_issues','schedules',
    'conversations','messages']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY site_only ON %I USING (site_id = app_site())', t);
  END LOOP;
END $$;

ALTER TABLE sites ENABLE ROW LEVEL SECURITY;
CREATE POLICY own_site ON sites USING (id = app_site() OR tenant_id = app_tenant());

-- Quyền của hai tài khoản database (hai role được tạo trong app/cli.py) -----
GRANT USAGE ON SCHEMA public TO chatbot_api, chatbot_worker;

GRANT SELECT, INSERT, UPDATE, DELETE ON
  sites, llm_credentials, sources, tab_settings, schedules, conversations, messages, rate_counters
  TO chatbot_api;
GRANT SELECT, DELETE ON kb_versions, kb_tabs, kb_rows, kb_chunks, kb_rules TO chatbot_api;
GRANT UPDATE ON kb_versions TO chatbot_api;
GRANT SELECT, INSERT, UPDATE ON ingest_jobs TO chatbot_api;
GRANT SELECT ON ingest_issues TO chatbot_api;

GRANT SELECT, INSERT, UPDATE, DELETE ON
  kb_versions, kb_tabs, kb_rows, kb_chunks, kb_rules, ingest_jobs, ingest_issues TO chatbot_worker;
GRANT SELECT, UPDATE ON sites, sources, schedules TO chatbot_worker;
GRANT SELECT ON tab_settings TO chatbot_worker;
GRANT SELECT, DELETE ON conversations, messages, rate_counters TO chatbot_worker;

-- Worker phải thấy việc cần làm của mọi site. Không có quyền nào trên llm_credentials.
CREATE POLICY worker_jobs      ON ingest_jobs TO chatbot_worker USING (true);
CREATE POLICY worker_schedules ON schedules   TO chatbot_worker USING (true);
CREATE POLICY worker_sources   ON sources     FOR SELECT TO chatbot_worker USING (true);
CREATE POLICY worker_sites     ON sites       FOR SELECT TO chatbot_worker USING (true);

-- Hai cửa tra cứu hẹp, dùng trước khi biết site nào -------------------------
CREATE FUNCTION find_site(p_site_key text)
RETURNS TABLE (site_id uuid, tenant_id uuid, allowed_origins text[], is_open boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT s.id, s.tenant_id, s.allowed_origins, s.status = 'active' AND t.status = 'active'
  FROM sites s JOIN tenants t ON t.id = s.tenant_id WHERE s.site_key = p_site_key
$$;

CREATE FUNCTION find_admin(p_key_hash bytea) RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT k.tenant_id FROM admin_keys k JOIN tenants t ON t.id = k.tenant_id
  WHERE k.key_hash = p_key_hash AND k.revoked_at IS NULL AND t.status = 'active'
$$;

REVOKE ALL ON FUNCTION find_site(text), find_admin(bytea) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION find_site(text), find_admin(bytea) TO chatbot_api;
