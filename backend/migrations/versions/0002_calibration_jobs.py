from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE calibration_jobs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            camera_id uuid NOT NULL,
            profile_id uuid NOT NULL,
            dataset_id uuid NOT NULL,
            retry_of_job_id uuid,
            worker_id uuid REFERENCES workers,
            profile_snapshot jsonb NOT NULL CHECK (jsonb_typeof(profile_snapshot) = 'object'),
            status text NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
            queued_at timestamptz NOT NULL DEFAULT now(),
            started_at timestamptz,
            deadline_at timestamptz,
            finished_at timestamptz,
            kalibr_version text,
            error_code text,
            error_message text,
            process_log_key text,
            UNIQUE (profile_id, id),
            UNIQUE (id, worker_id),
            UNIQUE (id, profile_id, dataset_id),
            FOREIGN KEY (camera_id, profile_id) REFERENCES calibration_profiles (camera_id, id),
            FOREIGN KEY (camera_id, dataset_id) REFERENCES calibration_datasets (camera_id, id),
            FOREIGN KEY (retry_of_job_id, profile_id, dataset_id)
                REFERENCES calibration_jobs (id, profile_id, dataset_id),
            CHECK (retry_of_job_id <> id),
            CHECK ((status = 'queued') = (worker_id IS NULL)),
            CHECK ((status = 'queued') = (started_at IS NULL)),
            CHECK ((status = 'queued') = (deadline_at IS NULL)),
            CHECK ((status IN ('succeeded', 'failed')) = (finished_at IS NOT NULL)),
            CHECK (started_at >= queued_at AND deadline_at > started_at),
            CHECK (finished_at >= started_at),
            CHECK (status <> 'succeeded' OR kalibr_version IS NOT NULL),
            CHECK ((status = 'failed') = (error_code IS NOT NULL)),
            CHECK (status = 'failed' OR error_message IS NULL)
        )
    """)
    op.execute("""
        CREATE INDEX jobs_queue ON calibration_jobs (queued_at, id) WHERE status = 'queued'
    """)
    op.execute("""
        CREATE INDEX jobs_deadlines ON calibration_jobs (deadline_at) WHERE status = 'running'
    """)
    op.execute("""
        CREATE UNIQUE INDEX jobs_active_worker ON calibration_jobs (worker_id)
        WHERE status = 'running'
    """)
    op.execute("""
        CREATE INDEX jobs_camera_history ON calibration_jobs (camera_id, queued_at DESC, id)
    """)
    op.execute("""
        CREATE TABLE calibration_results (
            job_id uuid PRIMARY KEY,
            profile_id uuid NOT NULL,
            yaml_key text NOT NULL UNIQUE,
            pdf_key text NOT NULL UNIQUE,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (profile_id, job_id),
            FOREIGN KEY (profile_id, job_id) REFERENCES calibration_jobs (profile_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE profile_working_results (
            profile_id uuid PRIMARY KEY REFERENCES calibration_profiles,
            job_id uuid NOT NULL,
            selected_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (profile_id, job_id) REFERENCES calibration_results (profile_id, job_id)
        )
    """)
    op.execute("""
        CREATE TABLE calibration_job_events (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            job_id uuid NOT NULL REFERENCES calibration_jobs,
            worker_id uuid,
            event_type text NOT NULL,
            status_after text NOT NULL,
            occurred_at timestamptz NOT NULL DEFAULT now(),
            details jsonb,
            FOREIGN KEY (job_id, worker_id) REFERENCES calibration_jobs (id, worker_id),
            CHECK ((event_type, status_after) IN (
                ('queued', 'queued'), ('claimed', 'running'), ('completed', 'succeeded'),
                ('failed', 'failed'), ('timed_out', 'failed')
            )),
            CHECK ((event_type = 'queued') = (worker_id IS NULL))
        )
    """)
    op.execute("""
        CREATE INDEX events_chronology ON calibration_job_events (job_id, occurred_at, id)
    """)
    op.execute("""
        CREATE FUNCTION check_job_result() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            affected uuid[];
        BEGIN
            IF TG_TABLE_NAME = 'calibration_jobs' THEN
                affected := ARRAY[NEW.id];
            ELSE
                affected := ARRAY[OLD.job_id, NEW.job_id];
            END IF;
            IF EXISTS (
                SELECT FROM calibration_jobs j
                LEFT JOIN calibration_results r ON r.job_id = j.id
                WHERE j.id = ANY(affected)
                  AND (j.status = 'succeeded') <> (r.job_id IS NOT NULL)
            ) THEN
                RAISE EXCEPTION 'Job status and result do not match' USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END
        $$
    """)
    op.execute("""
        CREATE CONSTRAINT TRIGGER job_requires_result
        AFTER INSERT OR UPDATE OF status ON calibration_jobs
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW
        EXECUTE FUNCTION check_job_result()
    """)
    op.execute("""
        CREATE CONSTRAINT TRIGGER result_requires_success
        AFTER INSERT OR UPDATE OF job_id OR DELETE ON calibration_results
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION check_job_result()
    """)


def downgrade() -> None:
    op.execute("DROP TABLE calibration_job_events, profile_working_results")
    op.execute("DROP TABLE calibration_results, calibration_jobs")
    op.execute("DROP FUNCTION check_job_result()")
