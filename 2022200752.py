import serial
import smtplib
import imaplib
import email
import time
import requests
import threading
import schedule
from datetime import datetime
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.header import Header

#  KONFIGURACIJA 
SERIAL_PORT   = "COM3"          
BAUD_RATE     = 9600

# Email podešavanja
EMAIL_SENDER   = "jovanspasov003@gmail.com"
EMAIL_PASSWORD = "rcklfybmlujgjwgo"  
EMAIL_RECEIVER = "jovanspasov003@gmail.com"
SMTP_SERVER    = "smtp.gmail.com"
SMTP_PORT      = 587

# ThingSpeak podešavanja
THINGSPEAK_WRITE_KEY = "88VZBESBEMBJB77S"
THINGSPEAK_READ_KEY  = "IKYHZTEFHAGJJDHE"
THINGSPEAK_CHANNEL   = "3363422"
THINGSPEAK_URL       = "https://api.thingspeak.com/update"
THINGSPEAK_READ_URL  = f"https://api.thingspeak.com/channels/{THINGSPEAK_CHANNEL}/feeds.json"

# Email provera intervala (sekunde)
EMAIL_CHECK_INTERVAL = 30

#  GLOBALNO STANJE
latest_data = {
    "temp": 0.0, "light": 0, "pir": 0,
    "dist": 0.0, "fan": 0, "light_state": 0,
    "garage": 0, "emergency": 0,
    "timestamp": ""
}

# Dnevna statistika (resetuje se u ponoć)
daily_stats = {
    "temps": [], "lights": [],
    "garage_opens": 0, "motion_count": 0
}

arduino = None
running = True


# SERIJSKA KOMUNIKACIJA 
def connect_arduino():
    global arduino
    try:
        arduino = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=2)
        time.sleep(2)
        print(f"Arduino povezan na {SERIAL_PORT}")
    except serial.SerialException as e:
        print(f"Greška pri povezivanju sa Arduinom: {e}")
        arduino = None


def send_command(cmd: str):
    # Šalje komandu Arduinu.
    if arduino and arduino.is_open:
        arduino.write((cmd + "\n").encode())
        print(f"[SERIAL] Poslato: {cmd}")
    else:
        print("[SERIAL] Arduino nije povezan!")


def parse_data(line: str):
    # Parsira DATA: liniju sa Arduina.
    try:
        parts = line.replace("DATA:", "").strip().split(",")
        if len(parts) == 8:
            latest_data["temp"]        = float(parts[0])
            latest_data["light"]       = int(parts[1])
            latest_data["pir"]         = int(parts[2])
            latest_data["dist"]        = float(parts[3])
            latest_data["fan"]         = int(parts[4])
            latest_data["light_state"] = int(parts[5])
            latest_data["garage"]      = int(parts[6])
            latest_data["emergency"]   = int(parts[7])
            latest_data["timestamp"]   = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            # Dnevna statistika
            daily_stats["temps"].append(latest_data["temp"])
            daily_stats["lights"].append(latest_data["light"])

            upload_to_thingspeak()
    except (ValueError, IndexError) as e:
        print(f"Greška pri parsiranju podataka: {e}")


def read_arduino():
    # Thread koji čita podatke sa Arduina.
    global running
    while running:
        if arduino and arduino.is_open:
            try:
                line = arduino.readline().decode("utf-8", errors="ignore").strip()
                if not line:
                    continue

                if line.startswith("DATA:"):
                    parse_data(line)

                elif line == "EVENT:MOTION":
                    daily_stats["motion_count"] += 1
                    print("[EVENT] Pokret detektovan!")
                    send_email(
                        subject=" Pokret detektovan",
                        body=f"PIR senzor je detektovao pokret u {datetime.now().strftime('%H:%M:%S')}."
                    )

                elif line == "EVENT:GARAGE_OPEN":
                    daily_stats["garage_opens"] += 1
                    print("[EVENT] Garažna vrata otvorena!")

                elif line == "EVENT:EMERGENCY":
                    print("[EMERGENCY] Aktiviran hitni slučaj!")
                    send_email(
                        subject=" HITNI SLUČAJ AKTIVIRAN",
                        body=(
                            f"Sistem hitnih slučajeva je aktiviran dugmetom u "
                            f"{datetime.now().strftime('%H:%M:%S')}.\n"
                            "Svi sistemi su isključeni. PIR detekcija je aktivna.\n\n"
                            "Da biste isključili emergency, pošaljite email sa Subject: EMERG_OFF"
                        )
                    )

                elif line.startswith("ACK:"):
                    print(f"[ACK] Arduino potvrda: {line}")

            except serial.SerialException:
                print("[SERIAL] Greška pri čitanju, pokušavam reconect...")
                time.sleep(3)
                connect_arduino()
        else:
            time.sleep(1)


#  THINGSPEAK 
def upload_to_thingspeak():
    # Šalje merenja na ThingSpeak.
    payload = {
        "api_key": THINGSPEAK_WRITE_KEY,
        "field1":  latest_data["temp"],
        "field2":  latest_data["light"],
        "field3":  latest_data["pir"],
        "field4":  latest_data["dist"],
        "field5":  latest_data["fan"],
        "field6":  latest_data["light_state"],
        "field7":  latest_data["garage"],
        "field8":  latest_data["emergency"],
    }
    try:
        r = requests.post(THINGSPEAK_URL, data=payload, timeout=5)
        if r.status_code == 200 and r.text != "0":
            print(f"[TS] Podaci poslati (entry: {r.text})")
        else:
            print(f"[TS] Greška: {r.status_code} / {r.text}")
    except requests.RequestException as e:
        print(f"[TS] Mrežna greška: {e}")


def fetch_thingspeak_daily():
    # Preuzima dnevne podatke sa ThingSpeaka (poslednji dan).
    today = datetime.now().strftime("%Y-%m-%d")
    url = (
        f"{THINGSPEAK_READ_URL}"
        f"?api_key={THINGSPEAK_READ_KEY}&start={today}%2000:00:00&results=8000"
    )
    try:
        r = requests.get(url, timeout=10)
        data = r.json()
        feeds = data.get("feeds", [])

        temps   = [float(f["field1"]) for f in feeds if f.get("field1")]
        lights  = [float(f["field2"]) for f in feeds if f.get("field2")]
        garages = [int(f["field7"])   for f in feeds if f.get("field7")]
        motions = [int(f["field3"])   for f in feeds if f.get("field3")]

        # Broji otvaranja garaže (prelaz 0→1)
        garage_opens = sum(
            1 for i in range(1, len(garages)) if garages[i-1] == 0 and garages[i] == 1
        )
        motion_count = sum(
            1 for i in range(1, len(motions)) if motions[i-1] == 0 and motions[i] == 1
        )

        return {
            "temp_min": round(min(temps), 1)   if temps  else "N/A",
            "temp_max": round(max(temps), 1)   if temps  else "N/A",
            "temp_avg": round(sum(temps)/len(temps), 1) if temps else "N/A",
            "light_min": round(min(lights), 1) if lights else "N/A",
            "light_max": round(max(lights), 1) if lights else "N/A",
            "light_avg": round(sum(lights)/len(lights), 1) if lights else "N/A",
            "garage_opens": garage_opens,
            "motion_count": motion_count,
        }
    except Exception as e:
        print(f"[TS] Greška pri preuzimanju podataka: {e}")
        return None


#  EMAIL 
def send_email(subject: str, body: str):
    # Šalje email sa zadatim naslovom i sadržajem.
    try:
        msg = MIMEMultipart()
        msg["From"]    = EMAIL_SENDER
        msg["To"]      = EMAIL_RECEIVER
        msg["Subject"] = Header(subject, "utf-8")
        msg.attach(MIMEText(body, "plain", "utf-8"))

        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT) as server:
            server.ehlo()
            server.starttls()
            server.login(EMAIL_SENDER, EMAIL_PASSWORD)
            server.sendmail(EMAIL_SENDER, EMAIL_RECEIVER, msg.as_string())
        print(f"[EMAIL] Poslat: {subject}")
    except smtplib.SMTPException as e:
        print(f"[EMAIL] Greška: {e}")


def send_daily_report():
    # Šalje dnevni izveštaj sa statistikama sa ThingSpeaka.
    print("[REPORT] Generišem dnevni izveštaj...")
    stats = fetch_thingspeak_daily()
    today = datetime.now().strftime("%d.%m.%Y")

    if stats:
        body = f"""DNEVNI IZVEŠTAJ - Pametni dom
Datum: {today}

--- TEMPERATURA ---
Minimalna: {stats['temp_min']} °C
Maksimalna: {stats['temp_max']} °C
Prosečna:   {stats['temp_avg']} °C

--- OSVETLJENOST ---
Minimalna: {stats['light_min']} %
Maksimalna: {stats['light_max']} %
Prosečna:   {stats['light_avg']} %

--- DOGAĐAJI ---
Otvaranja garaže:  {stats['garage_opens']}
Detekcija pokreta: {stats['motion_count']}

Izveštaj generisan automatski.
"""
    else:
        body = f"Dnevni izveštaj za {today} nije mogao biti generisan (greška pri čitanju podataka)."

    send_email(subject=f"📊 Dnevni izveštaj - Pametni dom {today}", body=body)

    # Reset lokalnih statistika
    daily_stats["temps"]         = []
    daily_stats["lights"]        = []
    daily_stats["garage_opens"]  = 0
    daily_stats["motion_count"]  = 0


#  EMAIL KOMANDE 
# Mapiranje Subject → Arduino komanda
SUBJECT_MAP = {
    "VEN_ON":    "VEN_ON",
    "VEN_OFF":   "VEN_OFF",
    "LIGHT_ON":  "LIGHT_ON",
    "LIGHT_OFF": "LIGHT_OFF",
    "PIR_ON":    "PIR_ON",
    "PIR_OFF":   "PIR_OFF",
    "GARAGE_ON": "GARAGE_ON",
    "GARAGE_OFF":"GARAGE_OFF",
    "EMERG_OFF": "EMERG_OFF",
}


def check_email_commands():
    # Proverava inbox za komande u Subject polju emaila (IMAP).
    try:
        mail = imaplib.IMAP4_SSL("imap.gmail.com")
        mail.login(EMAIL_SENDER, EMAIL_PASSWORD)
        mail.select("inbox")

        _, data = mail.search(None, "UNSEEN")

        for num in data[0].split():
            _, msg_data = mail.fetch(num, "(RFC822)")
            raw = msg_data[0][1]
            msg = email.message_from_bytes(raw)
            subject = email.header.decode_header(msg["Subject"])[0][0]
            if isinstance(subject, bytes):
                subject = subject.decode()
            subject = subject.strip().upper()

            print(f"[EMAIL CMD] Primljeno: {subject}")
            if subject in SUBJECT_MAP:
                cmd = SUBJECT_MAP[subject]
                send_command(cmd)
                send_email(
                    subject=f"✅ Komanda izvršena: {cmd}",
                    body=f"Komanda '{cmd}' je uspešno prosleđena Arduinu."
                )

            # Označi kao pročitano bez obzira da li je komanda poznata
            mail.store(num, "+FLAGS", "\\Seen")

        mail.logout()
    except imaplib.IMAP4.error as e:
        print(f"[EMAIL CMD] Greška autentifikacije/IMAP: {e}")
    except Exception as e:
        print(f"[EMAIL CMD] Greška: {e}")


def manual_command_loop():
    # Serijski terminal - rucno unošenje komandi.
    print("\nKomande: VEN_ON/OFF | LIGHT_ON/OFF | PIR_ON/OFF | GARAGE_ON/OFF | EMERG_OFF | STATUS | QUIT")
    while running:
        try:
            cmd = input("> ").strip().upper()
            if cmd == "QUIT":
                break
            elif cmd == "STATUS":
                print(f"Podaci: {latest_data}")
            elif cmd in SUBJECT_MAP:
                send_command(cmd)
            else:
                print(f"Nepoznata komanda: {cmd}")
        except (EOFError, KeyboardInterrupt):
            break


#  MAIN 
def main():
    global running

    print("=== Pametni dom - Python kontroler ===")
    connect_arduino()

    # Pokretanje thread-a za čitanje Arduina
    read_thread = threading.Thread(target=read_arduino, daemon=True)
    read_thread.start()

    # Zakazivanje dnevnog izveštaja u 23:59
    schedule.every().day.at("23:59").do(send_daily_report)

    # Zakazivanje provere emaila
    schedule.every(EMAIL_CHECK_INTERVAL).seconds.do(check_email_commands)

    # Schedule thread
    def run_schedule():
        while running:
            schedule.run_pending()
            time.sleep(1)

    sched_thread = threading.Thread(target=run_schedule, daemon=True)
    sched_thread.start()

    # Ručne komande (blokira main thread)
    try:
        manual_command_loop()
    finally:
        running = False
        if arduino and arduino.is_open:
            arduino.close()
        print("Program završen.")


if __name__ == "__main__":
    main()
