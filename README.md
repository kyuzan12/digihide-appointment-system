# DigiHIDE Appointment System

Django + PostgreSQL + HTMX + Bootstrap. Development setup uses WSL2 (Ubuntu 24.04).

## Run locally
```bash
sudo service postgresql start
source venv/bin/activate
python manage.py migrate
python manage.py seed_demo      # creates demo data and the demo accounts below (DEBUG=True only)
python manage.py runserver
```
Open http://127.0.0.1:8000. Staff log in at http://127.0.0.1:8000/accounts/login/

## Demo staff accounts (development only)
Created by `python manage.py seed_demo`. Password for all: `DemoPass123!`

| Username | Role | What it can do |
|---|---|---|
| admin1 | System Admin | Staff accounts, providers, services, FAQ, audit trail, usage counts only |
| frontdesk1 | Front Desk / Nurse | Approve/reschedule/cancel appointments, walk-in booking, calendar, availability, patients, helpline |
| doctor1 | Provider (Head Doctor) | Own appointments, calendar, availability, patients |
| doctor2 | Provider | Own appointments, calendar, availability, patients |

Never use these accounts or this password in production. The seed command is blocked when DEBUG=False.
To make your own System Admin instead: `python manage.py createsuperuser`

## Tests
```bash
python manage.py test
```
