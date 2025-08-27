#!/usr/bin/env python3
import argparse
import yaml
import shutil
import os
from datetime import datetime
import subprocess
import gzip
import logging
import boto3
import requests

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

def load_config(config_file='config.yaml'):
    """Loads configuration from a YAML file."""
    try:
        with open(config_file, 'r') as f:
            return yaml.safe_load(f)
    except FileNotFoundError:
        return {} # Return empty dict if not found, as it's optional now
    except yaml.YAMLError as e:
        logging.error(f"Error parsing {config_file}: {e}")
        return None

def save_config(config, config_file='config.yaml'):
    """Saves configuration to a YAML file."""
    try:
        with open(config_file, 'w') as f:
            yaml.dump(config, f, default_flow_style=False)
        logging.info(f"Configuration saved to {config_file}")
        return True
    except Exception as e:
        logging.error(f"Error saving configuration to {config_file}: {e}")
        return False

def get_db_config(args, config):
    """
    Determines the database configuration to use.
    CLI arguments override the config file.
    """
    if args.db_name and args.db_name in config:
        db_config = config[args.db_name]
    else:
        db_config = {}

    # Override with CLI args if provided
    db_config['type'] = args.db_type or db_config.get('type')
    db_config['path'] = args.db_path or db_config.get('path')
    db_config['host'] = args.db_host or db_config.get('host')
    db_config['port'] = args.db_port or db_config.get('port')
    db_config['user'] = args.db_user or db_config.get('user')
    db_config['password'] = args.db_password or db_config.get('password')
    db_config['dbname'] = args.db_dbname or db_config.get('dbname')
    
    return db_config

def get_s3_config(args, config):
    """Gets S3 config from args or config file."""
    s3_config = config.get('s3', {})
    s3_config['bucket_name'] = args.s3_bucket or s3_config.get('bucket_name')
    s3_config['aws_access_key_id'] = args.s3_access_key or s3_config.get('aws_access_key_id')
    s3_config['aws_secret_access_key'] = args.s3_secret_key or s3_config.get('aws_secret_access_key')
    s3_config['region_name'] = args.s3_region or s3_config.get('region_name')
    return s3_config if s3_config.get('bucket_name') else None

def get_slack_config(args, config):
    """Gets Slack config from args or config file."""
    slack_config = config.get('slack', {})
    slack_config['webhook_url'] = args.slack_webhook or slack_config.get('webhook_url')
    return slack_config if slack_config.get('webhook_url') else None

def compress_file(filepath):
    output_filepath = f"{filepath}.gz"
    try:
        with open(filepath, 'rb') as f_in:
            with gzip.open(output_filepath, 'wb') as f_out:
                shutil.copyfileobj(f_in, f_out)
        os.remove(filepath) # Remove original uncompressed file
        logging.info(f"Compressed {filepath} to {output_filepath}")
        return output_filepath
    except Exception as e:
        logging.error(f"Error compressing file {filepath}: {e}")
        return None

def decompress_file(filepath):
    """Decompresses a .gz file."""
    if not filepath.endswith('.gz'):
        logging.warning(f"File {filepath} is not a gzipped file. Skipping decompression.")
        return filepath

    output_filepath = filepath[:-3] # Remove .gz
    try:
        with gzip.open(filepath, 'rb') as f_in:
            with open(output_filepath, 'wb') as f_out:
                shutil.copyfileobj(f_in, f_out)
        logging.info(f"Decompressed {filepath} to {output_filepath}")
        return output_filepath
    except Exception as e:
        logging.error(f"Error decompressing file {filepath}: {e}")
        return None

def upload_to_s3(filepath, s3_config):
    bucket_name = s3_config['bucket_name']
    s3_key = os.path.basename(filepath)
    
    try:
        s3 = boto3.client(
            's3',
            aws_access_key_id=s3_config.get('aws_access_key_id'),
            aws_secret_access_key=s3_config.get('aws_secret_access_key'),
            region_name=s3_config.get('region_name')
        )
        s3.upload_file(filepath, bucket_name, s3_key)
        logging.info(f"Successfully uploaded {filepath} to s3://{bucket_name}/{s3_key}")
        return True
    except Exception as e:
        logging.error(f"Error uploading {filepath} to S3: {e}")
        return False

def send_slack_notification(message, slack_config):
    webhook_url = slack_config['webhook_url']
    payload = {'text': message}
    try:
        response = requests.post(webhook_url, json=payload)
        response.raise_for_status() # Raise an exception for HTTP errors
        logging.info(f"Slack notification sent: {message}")
        return True
    except requests.exceptions.RequestException as e:
        logging.error(f"Error sending Slack notification: {e}")
        return False

def backup_sqlite(db_name, db_config, global_config):
    db_path = db_config['path']
    if not os.path.exists(db_path):
        logging.error(f"Database file not found at {db_path}")
        return False

    backup_dir = 'backups'
    if not os.path.exists(backup_dir):
        os.makedirs(backup_dir)

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_filename = f"{db_name}_{timestamp}.db"
    backup_path = os.path.join(backup_dir, backup_filename)

    try:
        shutil.copy2(db_path, backup_path)
        logging.info(f"Successfully backed up '{db_name}' to '{backup_path}'")
        compressed_path = compress_file(backup_path)
        
        if compressed_path and 's3' in global_config:
            upload_to_s3(compressed_path, global_config['s3'])
        
        if 'slack' in global_config:
            send_slack_notification(f"Backup of {db_name} successful! File: {os.path.basename(compressed_path)}", global_config['slack'])

        return compressed_path is not None
    except Exception as e:
        logging.error(f"Error backing up database: {e}")
        if 'slack' in global_config:
            send_slack_notification(f"Backup of {db_name} failed: {e}", global_config['slack'])
        return False

def backup_postgres(db_name, db_config, global_config):
    backup_dir = 'backups'
    if not os.path.exists(backup_dir):
        os.makedirs(backup_dir)

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_filename = f"{db_name}_{timestamp}.sql"
    backup_path = os.path.join(backup_dir, backup_filename)

    env = os.environ.copy()
    if 'password' in db_config:
        env['PGPASSWORD'] = db_config['password']

    command = [
        'pg_dump',
        f'-h{db_config.get('host', 'localhost')}',
        f'-p{db_config.get('port', 5432)}',
        f'-U{db_config['user']}',
        f'-d{db_config['dbname']}',
        f'-f{backup_path}'
    ]

    try:
        logging.info(f"Starting PostgreSQL backup for '{db_name}'...")
        result = subprocess.run(command, env=env, check=True, capture_output=True, text=True)
        logging.info(f"PostgreSQL backup stdout: {result.stdout}")
        if result.stderr:
            logging.warning(f"PostgreSQL backup stderr: {result.stderr}")
        logging.info(f"Successfully backed up '{db_name}' to '{backup_path}'")
        compressed_path = compress_file(backup_path)
        
        if compressed_path and 's3' in global_config:
            upload_to_s3(compressed_path, global_config['s3'])

        if 'slack' in global_config:
            send_slack_notification(f"Backup of {db_name} successful! File: {os.path.basename(compressed_path)}", global_config['slack'])

        return compressed_path is not None
    except subprocess.CalledProcessError as e:
        logging.error(f"Error during PostgreSQL backup for '{db_name}': {e}")
        logging.error(f"Command: {' '.join(e.cmd)}")
        logging.error(f"Stdout: {e.stdout}")
        logging.error(f"Stderr: {e.stderr}")
        if 'slack' in global_config:
            send_slack_notification(f"Backup of {db_name} failed: {e}", global_config['slack'])
        return False
    except FileNotFoundError:
        logging.error("pg_dump command not found. Please ensure PostgreSQL client tools are installed and in your PATH.")
        if 'slack' in global_config:
            send_slack_notification(f"Backup of {db_name} failed: pg_dump not found.", global_config['slack'])
        return False
    except Exception as e:
        logging.error(f"An unexpected error occurred during PostgreSQL backup: {e}")
        if 'slack' in global_config:
            send_slack_notification(f"Backup of {db_name} failed: {e}", global_config['slack'])
        return False

def backup_mysql(db_name, db_config, global_config):
    backup_dir = 'backups'
    if not os.path.exists(backup_dir):
        os.makedirs(backup_dir)

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_filename = f"{db_name}_{timestamp}.sql"
    backup_path = os.path.join(backup_dir, backup_filename)

    command = [
        'mysqldump',
        f'-h{db_config.get('host', 'localhost')}',
        f'-P{db_config.get('port', 3306)}',
        f'-u{db_config['user']}',
    ]
    if 'password' in db_config:
        command.append(f'-p{db_config['password']}')
    command.append(db_config['dbname'])

    try:
        logging.info(f"Starting MySQL backup for '{db_name}'...")
        with open(backup_path, 'w') as f:
            result = subprocess.run(command, check=True, stdout=f, stderr=subprocess.PIPE, text=True)
        if result.stderr:
            logging.warning(f"MySQL backup stderr: {result.stderr}")
        logging.info(f"Successfully backed up '{db_name}' to '{backup_path}'")
        compressed_path = compress_file(backup_path)
        
        if compressed_path and 's3' in global_config:
            upload_to_s3(compressed_path, global_config['s3'])

        if 'slack' in global_config:
            send_slack_notification(f"Backup of {db_name} successful! File: {os.path.basename(compressed_path)}", global_config['slack'])

        return compressed_path is not None
    except subprocess.CalledProcessError as e:
        logging.error(f"Error during MySQL backup for '{db_name}': {e}")
        logging.error(f"Command: {' '.join(e.cmd)}")
        logging.error(f"Stdout: {e.stdout}")
        logging.error(f"Stderr: {e.stderr}")
        if 'slack' in global_config:
            send_slack_notification(f"Backup of {db_name} failed: {e}", global_config['slack'])
        return False
    except FileNotFoundError:
        logging.error("mysqldump command not found. Please ensure MySQL client tools are installed and in your PATH.")
        if 'slack' in global_config:
            send_slack_notification(f"Backup of {db_name} failed: mysqldump not found.", global_config['slack'])
        return False
    except Exception as e:
        logging.error(f"An unexpected error occurred during MySQL backup: {e}")
        if 'slack' in global_config:
            send_slack_notification(f"Backup of {db_name} failed: {e}", global_config['slack'])
        return False

def restore_sqlite(db_name, db_config, backup_file, global_config):
    """Restores a SQLite database from a backup file."""
    db_path = db_config['path']
    
    if not os.path.exists(backup_file):
        logging.error(f"Backup file not found at {backup_file}")
        return False

    try:
        decompressed_backup = decompress_file(backup_file)
        if not decompressed_backup:
            return False

        shutil.copy2(decompressed_backup, db_path)
        logging.info(f"Successfully restored '{db_name}' from '{backup_file}' to '{db_path}'")
        
        if decompressed_backup != backup_file: # if the file was decompressed
             os.remove(decompressed_backup)

        if 'slack' in global_config:
            send_slack_notification(f"Restore of {db_name} from {os.path.basename(backup_file)} successful!", global_config['slack'])
        return True
    except Exception as e:
        logging.error(f"Error restoring SQLite database: {e}")
        if 'slack' in global_config:
            send_slack_notification(f"Restore of {db_name} failed: {e}", global_config['slack'])
        return False

def restore_postgres(db_name, db_config, backup_file, global_config):
    """Restores a PostgreSQL database from a backup file."""
    if not os.path.exists(backup_file):
        logging.error(f"Backup file not found at {backup_file}")
        return False

    decompressed_backup = decompress_file(backup_file)
    if not decompressed_backup:
        return False

    env = os.environ.copy()
    if 'password' in db_config:
        env['PGPASSWORD'] = db_config['password']

    command = [
        'psql',
        f'-h{db_config.get('host', 'localhost')}',
        f'-p{db_config.get('port', 5432)}',
        f'-U{db_config['user']}',
        f'-d{db_config['dbname']}',
        f'-f{decompressed_backup}'
    ]

    try:
        logging.info(f"Starting PostgreSQL restore for '{db_name}' from '{backup_file}'...")
        result = subprocess.run(command, env=env, check=True, capture_output=True, text=True)
        logging.info(f"PostgreSQL restore stdout: {result.stdout}")
        if result.stderr:
            logging.warning(f"PostgreSQL restore stderr: {result.stderr}")
        logging.info(f"Successfully restored '{db_name}' from '{backup_file}'")
        
        if decompressed_backup != backup_file:
            os.remove(decompressed_backup)

        if 'slack' in global_config:
            send_slack_notification(f"Restore of {db_name} from {os.path.basename(backup_file)} successful!", global_config['slack'])
        return True
    except subprocess.CalledProcessError as e:
        logging.error(f"Error during PostgreSQL restore for '{db_name}': {e}")
        logging.error(f"Command: {' '.join(e.cmd)}")
        logging.error(f"Stdout: {e.stdout}")
        logging.error(f"Stderr: {e.stderr}")
        if 'slack' in global_config:
            send_slack_notification(f"Restore of {db_name} failed: {e}", global_config['slack'])
        return False
    except FileNotFoundError:
        logging.error("psql command not found. Please ensure PostgreSQL client tools are installed and in your PATH.")
        if 'slack' in global_config:
            send_slack_notification(f"Restore of {db_name} failed: psql not found.", global_config['slack'])
        return False
    except Exception as e:
        logging.error(f"An unexpected error occurred during PostgreSQL restore: {e}")
        if 'slack' in global_config:
            send_slack_notification(f"Restore of {db_name} failed: {e}", global_config['slack'])
        return False

def restore_mysql(db_name, db_config, backup_file, global_config):
    """Restores a MySQL database from a backup file."""
    if not os.path.exists(backup_file):
        logging.error(f"Backup file not found at {backup_file}")
        return False

    decompressed_backup = decompress_file(backup_file)
    if not decompressed_backup:
        return False

    command = [
        'mysql',
        f'-h{db_config.get('host', 'localhost')}',
        f'-P{db_config.get('port', 3306)}',
        f'-u{db_config['user']}',
    ]
    if 'password' in db_config:
        command.append(f'-p{db_config['password']}')
    command.append(db_config['dbname'])

    try:
        logging.info(f"Starting MySQL restore for '{db_name}' from '{backup_file}'...")
        with open(decompressed_backup, 'r') as f:
            result = subprocess.run(command, check=True, stdin=f, stderr=subprocess.PIPE, text=True)
        if result.stderr:
            logging.warning(f"MySQL restore stderr: {result.stderr}")
        logging.info(f"Successfully restored '{db_name}' from '{backup_file}'")

        if decompressed_backup != backup_file:
            os.remove(decompressed_backup)

        if 'slack' in global_config:
            send_slack_notification(f"Restore of {db_name} from {os.path.basename(backup_file)} successful!", global_config['slack'])
        return True
    except subprocess.CalledProcessError as e:
        logging.error(f"Error during MySQL restore for '{db_name}': {e}")
        logging.error(f"Command: {' '.join(e.cmd)}")
        logging.error(f"Stderr: {e.stderr}")
        if 'slack' in global_config:
            send_slack_notification(f"Restore of {db_name} failed: {e}", global_config['slack'])
        return False
    except FileNotFoundError:
        logging.error("mysql command not found. Please ensure MySQL client tools are installed and in your PATH.")
        if 'slack' in global_config:
            send_slack_notification(f"Restore of {db_name} failed: mysql not found.", global_config['slack'])
        return False
    except Exception as e:
        logging.error(f"An unexpected error occurred during MySQL restore: {e}")
        if 'slack' in global_config:
            send_slack_notification(f"Restore of {db_name} failed: {e}", global_config['slack'])
        return False

def main():
    parser = argparse.ArgumentParser(description='A command-line utility for backing up and restoring databases.', add_help=False)
    
    # General options
    parser.add_argument('-h', '--help', action='help', default=argparse.SUPPRESS, help='Show this help message and exit.')
    parser.add_argument('--config-file', default='config.yaml', help='Path to the configuration file.')

    subparsers = parser.add_subparsers(dest='command', help='Available commands')

    # Parent parser for common DB and service arguments
    parent_parser = argparse.ArgumentParser(add_help=False)
    parent_parser.add_argument('--db-name', help='The name of the database configuration to use from config file (optional).')
    parent_parser.add_argument('--db-type', choices=['sqlite', 'postgres', 'mysql'], help='Database type.')
    parent_parser.add_argument('--db-path', help='Path for SQLite database.')
    parent_parser.add_argument('--db-host', help='Database host.')
    parent_parser.add_argument('--db-port', type=int, help='Database port.')
    parent_parser.add_argument('--db-user', help='Database user.')
    parent_parser.add_argument('--db-password', help='Database password.')
    parent_parser.add_argument('--db-dbname', help='Database name.')
    parent_parser.add_argument('--s3-bucket', help='S3 bucket name.')
    parent_parser.add_argument('--s3-access-key', help='S3 access key.')
    parent_parser.add_argument('--s3-secret-key', help='S3 secret key.')
    parent_parser.add_argument('--s3-region', help='S3 region.')
    parent_parser.add_argument('--slack-webhook', help='Slack webhook URL.')

    # Backup command
    backup_parser = subparsers.add_parser('backup', help='Perform a database backup', parents=[parent_parser])
    
    # Restore command
    restore_parser = subparsers.add_parser('restore', help='Restore a database from a backup', parents=[parent_parser])
    restore_parser.add_argument('backup_file', help='The path to the backup file to restore.')

    # Test connection command
    test_conn_parser = subparsers.add_parser('test-connection', help='Test the connection to a database', parents=[parent_parser])

    # Config command
    config_parser = subparsers.add_parser('config', help='Manage the configuration file.')
    config_subparsers = config_parser.add_subparsers(dest='config_command', help='Config commands')
    
    config_set_parser = config_subparsers.add_parser('set', help='Set a configuration value')
    config_set_parser.add_argument('key', help='The configuration key to set (e.g., sqlite_db.path)')
    config_set_parser.add_argument('value', help='The value to set')

    config_get_parser = config_subparsers.add_parser('get', help='Get a configuration value')
    config_get_parser.add_argument('key', help='The configuration key to get')

    args = parser.parse_args()
    config = load_config(args.config_file)

    if args.command == 'config':
        if args.config_command == 'set':
            keys = args.key.split('.')
            d = config
            for key in keys[:-1]:
                d = d.setdefault(key, {})
            d[keys[-1]] = args.value
            save_config(config, args.config_file)
        elif args.config_command == 'get':
            keys = args.key.split('.')
            d = config
            for key in keys:
                d = d.get(key)
            print(d)
        return

    db_config = get_db_config(args, config)
    s3_config = get_s3_config(args, config)
    slack_config = get_slack_config(args, config)
    
    global_config = {}
    if s3_config: global_config['s3'] = s3_config
    if slack_config: global_config['slack'] = slack_config

    db_name = args.db_name or db_config.get('dbname') or 'default_db'

    if not db_config or not db_config.get('type'):
        logging.error("Database type must be specified either via --db-type or in the config file.")
        parser.print_help()
        return

    if args.command == 'backup':
        if db_config['type'] == 'sqlite':
            backup_sqlite(db_name, db_config, global_config)
        elif db_config['type'] == 'postgres':
            backup_postgres(db_name, db_config, global_config)
        elif db_config['type'] == 'mysql':
            backup_mysql(db_name, db_config, global_config)

    elif args.command == 'restore':
        if db_config['type'] == 'sqlite':
            restore_sqlite(db_name, db_config, args.backup_file, global_config)
        elif db_config['type'] == 'postgres':
            restore_postgres(db_name, db_config, args.backup_file, global_config)
        elif db_config['type'] == 'mysql':
            restore_mysql(db_name, db_config, args.backup_file, global_config)
            
    elif args.command == 'test-connection':
        # This is a placeholder for the connection testing logic
        logging.info(f"Testing connection for {db_name}...")
        # In a real implementation, you would try to connect to the DB here
        # For now, we'll just assume it's successful if we have a db_type
        if db_config.get('type'):
            logging.info("Connection test successful (placeholder).")
        else:
            logging.error("Connection test failed: No database type specified.")

    else:
        parser.print_help()

if __name__ == '__main__':
    main()