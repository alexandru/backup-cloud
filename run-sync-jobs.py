#!/usr/bin/env python3

import json
import subprocess
import datetime
import os
import sys
import smtplib
import socket
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import formatdate

JOBS_FILE = os.environ.get('JOBS_FILE', '/config/jobs.json')
PID_FILE = os.environ.get('PID_FILE', '/var/run/run-sync-jobs.pid')
OUTCOME_FILE = os.environ.get('OUTCOME_FILE', '/var/run/run-sync-jobs.failed')

# SMTP configuration from environment variables
SMTP_HOST = os.environ.get('SMTP_HOST', '')
try:
    SMTP_PORT = int(os.environ.get('SMTP_PORT', '587'))
except ValueError:
    SMTP_PORT = 587  # Default to standard submission port
SMTP_USER = os.environ.get('SMTP_USER', '')
SMTP_PASSWORD = os.environ.get('SMTP_PASSWORD', '')
SMTP_FROM = os.environ.get('SMTP_FROM', '')
SMTP_TO = os.environ.get('SMTP_TO', '')
SMTP_USE_TLS = os.environ.get('SMTP_USE_TLS', 'true').lower() in ('true', '1', 'yes')

# Check for existing PID file and running process (no third-party libraries)
def pid_exists(pid):
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    else:
        return True

def send_email_notification(subject, body):
    """Send email notification if SMTP is configured."""
    if not all([SMTP_HOST, SMTP_FROM, SMTP_TO]):
        # SMTP not configured, skip sending email
        print(f"[{datetime.datetime.now()}] SMTP not configured, skipping email notification", flush=True)
        return
    
    server = None
    try:
        # Create message
        msg = MIMEMultipart()
        msg['From'] = SMTP_FROM
        msg['To'] = SMTP_TO
        msg['Date'] = formatdate(localtime=True)
        msg['Subject'] = subject
        
        # Add hostname to body for identification
        hostname = socket.gethostname()
        full_body = f"Host: {hostname}\nTime: {datetime.datetime.now()}\n\n{body}"
        msg.attach(MIMEText(full_body, 'plain'))
        
        # Connect to SMTP server and send email
        print(f"[{datetime.datetime.now()}] Connecting to SMTP server {SMTP_HOST}:{SMTP_PORT}...", flush=True)
        
        server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30)
        server.ehlo()
        
        if SMTP_USE_TLS:
            server.starttls()
            server.ehlo()
        
        if SMTP_USER and SMTP_PASSWORD:
            server.login(SMTP_USER, SMTP_PASSWORD)
        
        # Handle multiple recipients with whitespace
        recipients = [email.strip() for email in SMTP_TO.split(',')]
        server.sendmail(SMTP_FROM, recipients, msg.as_string())
        
        print(f"[{datetime.datetime.now()}] Email notification sent successfully to {SMTP_TO}", flush=True)
    except Exception as e:
        print(f"[{datetime.datetime.now()}] Failed to send email notification: {str(e)}", file=sys.stderr, flush=True)
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                pass  # Ignore errors during cleanup

def main():
    if not os.path.exists(JOBS_FILE):
        raise FileNotFoundError(f"Jobs file not found: {JOBS_FILE}")

    with open(JOBS_FILE, 'r') as f:
        jobs = json.load(f)

    timestamp = datetime.datetime.now().strftime('%Y-%m-%d.%H-%M-%S')
    failed_jobs = []
    
    for job in jobs:
        source = job.get('source')
        destination = job.get('destination')
        sync_params = job.get('sync_params', '')
        backup_dir = job.get('backup_dir', '')
        backup_dir_param = f'--backup-dir "{backup_dir}/{timestamp}"' if backup_dir else ''

        print(f"[{datetime.datetime.now()}] ------------------------------------------------", flush=True)
        cmd = f'rclone sync "{source}" "{destination}" -v --transfers 4 --checkers 8 {sync_params} {backup_dir_param}'
        print(f"[{datetime.datetime.now()}] Executing command:", flush=True)
        print(cmd, flush=True)
        result = subprocess.run(cmd, shell=True)
        if result.returncode == 0:
            print(f"[{datetime.datetime.now()}] Backup completed successfully", flush=True)
        else:
            error_msg = f"Backup failed with exit code {result.returncode}"
            print(f"[{datetime.datetime.now()}] {error_msg}", file=sys.stderr, flush=True)
            failed_jobs.append({
                'source': source,
                'destination': destination,
                'exit_code': result.returncode,
                'command': cmd
            })
    
    # If any jobs failed, raise an exception
    if failed_jobs:
        error_details = "\n".join([
            f"- Source: {job['source']}, Destination: {job['destination']}, Exit Code: {job['exit_code']}"
            for job in failed_jobs
        ])
        raise Exception(f"{len(failed_jobs)} job(s) failed:\n{error_details}")

if __name__ == '__main__':
    if os.path.exists(PID_FILE):
        try:
            with open(PID_FILE, 'r') as pf:
                existing_pid = int(pf.read().strip())
            if existing_pid != os.getpid() and pid_exists(existing_pid):
                print(f"Another instance is already running with PID {existing_pid}. Exiting.", flush=True)
                sys.exit(0)
        except Exception:
            pass  # PID file corrupt or unreadable

    # Write current PID to file
    with open(PID_FILE, 'w') as pf:
        pf.write(str(os.getpid()))
    try:
        main()
        # Execution was successful, delete OUTCOME_FILE if it exists
        if os.path.exists(OUTCOME_FILE):
            os.remove(OUTCOME_FILE)
    except Exception as e:
        error_message = f"Backup failed: {str(e)}"
        # Error occurred, write to OUTCOME_FILE
        with open(OUTCOME_FILE, 'w') as ef:
            ef.write(f"{error_message}\n")
        
        # Send email notification if SMTP is configured
        send_email_notification(
            subject="Backup Cloud: Synchronization Failed",
            body=error_message
        )
        
        # Re-raise the exception to maintain exit code behavior
        raise
    finally:
        if os.path.exists(PID_FILE):
            os.remove(PID_FILE)  # Clean up PID file on exit
