"""
Agent to extract weekly tasks from Google Calendar and print them as tickets.
Remembers printed tasks to avoid duplicates.
"""
import os
import pickle
from datetime import datetime, timedelta
from src.task_card_generator.html_generator import create_task_html_image
from src.task_card_generator.printer import print_to_thermal_printer  # Corrected import
from google.oauth2.credentials import Credentials

# Google Calendar API imports
from googleapiclient.discovery import build
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request

SCOPES = ['https://www.googleapis.com/auth/calendar.readonly']
PRINTED_TASKS_FILE = 'printed_tasks.pkl'


def get_calendar_service():
    creds = None
    if os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
            creds = flow.run_local_server(port=0)
        with open('token.json', 'w') as token:
            token.write(creds.to_json())
    service = build('calendar', 'v3', credentials=creds)
    return service


def get_week_events(service):
    now = datetime.utcnow()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=7)
    events_result = service.events().list(
        calendarId='primary',
        timeMin=start.isoformat() + 'Z',
        timeMax=end.isoformat() + 'Z',
        singleEvents=True,
        orderBy='startTime'
    ).execute()
    return events_result.get('items', [])


def load_printed_tasks():
    if os.path.exists(PRINTED_TASKS_FILE):
        with open(PRINTED_TASKS_FILE, 'rb') as f:
            return pickle.load(f)
    return set()


def save_printed_tasks(task_ids):
    with open(PRINTED_TASKS_FILE, 'wb') as f:
        pickle.dump(task_ids, f)


def main():
    service = get_calendar_service()
    events = get_week_events(service)
    printed_tasks = load_printed_tasks()
    new_printed = set(printed_tasks)

    for event in events:
        event_id = event['id']
        if event_id in printed_tasks:
            continue
        task = {
            'title': event.get('summary', 'No Title'),
            'due_date': event['start'].get('dateTime', event['start'].get('date', '')),
            'priority': 'MEDIUM',  # You can customize priority logic
        }
        image_path = create_task_html_image(task)
        print_to_thermal_printer(image_path)  # Send image to printer
        print(f"Printed: {task['title']}")
        new_printed.add(event_id)

    save_printed_tasks(new_printed)

if __name__ == "__main__":
    main()
