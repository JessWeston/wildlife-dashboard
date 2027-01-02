# wildlife-dashboard
For managing wildlife photos emailed to my inbox from connected cameras

## Mac Setup Instructions

    1. Install Docker Desktop for Mac (Apple Silicon or Intel) from docker.com and open it so the Docker engine is running.

    2. Unzip the project and open Terminal in the wildlife-dashboard folder:
    Bash

       > cd ~/Downloads/wildlife-dashboard

    3. Create your .env file from the example:
    Bash

       > cp .env.example .env

    4. Open .env and replace xxxx xxxx xxxx xxxx with a Google App Password generated for photos@tekorowaiowaiheke.org (Google Account → Security → 2-Step Verification → App passwords).

    5. Start the system:
    Bash

       > docker compose up -d --build

    6. View logs (optional) to watch it pull in your first emails:
    Bash

       > docker compose logs -f worker

    Open the dashboard:

        On your Mac: http://localhost:8080

        On your manager's computer (same office Wi-Fi/LAN): run ipconfig getifaddr en0 in Terminal to get your Mac's local IP (e.g., 192.168.1.50), then open [http://192.168.1.50:8080](http://192.168.1.50:8080).
