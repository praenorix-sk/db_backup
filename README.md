# db_backup
Project URL:[https://github.com/praenorix-sk/db_backup](https://roadmap.sh/projects/database-backup-utility)

A command-line utility for backing up databases.

## Setup

1.  **Install Dependencies:**
    ```bash
    pip install -r requirements.txt
    ```

2.  **Configure Databases:**
    Edit `config.yaml` to define your database connections. Examples for SQLite, PostgreSQL, and MySQL are provided.

## Usage

### Backup a Database

To backup a database defined in `config.yaml`:

```bash
python main.py backup <db_name>
```

Replace `<db_name>` with the name of the database configuration (e.g., `sqlite_db`, `postgres_db`, `mysql_db`).

Backups will be stored in the `backups/` directory and will be compressed (`.gz` extension).

