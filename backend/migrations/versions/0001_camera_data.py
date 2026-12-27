from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE users (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            email_normalized text NOT NULL UNIQUE,
            password_hash text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE user_sessions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES users,
            token_hash text NOT NULL UNIQUE,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            CHECK (expires_at > created_at),
            CHECK (revoked_at >= created_at)
        )
    """)
    op.execute("CREATE INDEX sessions_by_user ON user_sessions (user_id)")
    op.execute("""
        CREATE TABLE cameras (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL REFERENCES users,
            inventory_code text NOT NULL,
            name text NOT NULL,
            description text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (owner_id, inventory_code)
        )
    """)
    op.execute("""
        CREATE TABLE calibration_profiles (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            camera_id uuid NOT NULL REFERENCES cameras,
            name text NOT NULL,
            image_width integer NOT NULL CHECK (image_width > 0),
            image_height integer NOT NULL CHECK (image_height > 0),
            image_topic text NOT NULL,
            model_code text NOT NULL,
            target_yaml text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (camera_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE calibration_datasets (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            camera_id uuid NOT NULL REFERENCES cameras,
            storage_key text NOT NULL UNIQUE,
            original_name text NOT NULL,
            size_bytes bigint NOT NULL CHECK (size_bytes > 0),
            captured_on date NOT NULL,
            comment text,
            uploaded_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (camera_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE workers (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            code text NOT NULL UNIQUE,
            credential_hash text NOT NULL UNIQUE,
            registered_at timestamptz NOT NULL DEFAULT now()
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE workers, calibration_datasets, calibration_profiles")
    op.execute("DROP TABLE cameras, user_sessions, users")
