#include <Servo.h>

// PIN DEFINICIJE 
// Senzori
#define PIN_LM35         A0
#define PIN_PHOTO        A1
#define PIN_PIR          2
#define PIN_TRIG         7
#define PIN_ECHO         8
#define PIN_BTN_LIGHT    3
#define PIN_BTN_EMERG    4

// Aktuatori
#define PIN_RELAY_FAN    5
#define PIN_RELAY_LIGHT  6
#define PIN_LED_MOTION   9
#define PIN_LED_RED      10
#define PIN_LED_GREEN    11
#define PIN_SERVO        12

//  KONSTANTE 
#define TEMP_HIGH        30.0
#define TEMP_LOW         24.0
#define LIGHT_THRESHOLD  30
#define DIST_THRESHOLD   10.0
#define MOTION_LED_TIME  10000UL

//  GLOBALNE PROMENLJIVE 
Servo garageServo;

// Modovi (auto = true znači auto mod je aktivan)
bool ventAuto     = false;
bool lightAuto    = false;
bool pirAuto      = false;
bool garageAuto   = false;
bool emergency    = false;

// Stanja
bool fanOn        = false;
bool lightOn      = false;
bool motionLedOn  = false;
bool garageOpen   = false;

// Merenja
float temperature    = 0.0;
int   lightPercent   = 0;
float distanceCm     = 0.0;
bool  pirDetected    = false;

// Tajmeri
unsigned long motionTimer    = 0;
bool          motionActive   = false;
unsigned long lastSendTime   = 0;
#define SEND_INTERVAL 2000UL  // šalje merenja svakih 2s

// Debounce dugmadi
unsigned long lastBtnLight = 0;
unsigned long lastBtnEmerg = 0;
#define DEBOUNCE_MS 50
bool prevBtnLight = HIGH;
bool prevBtnEmerg = HIGH;

//  SETUP 
void setup() {
  Serial.begin(9600);

  pinMode(PIN_PIR,       INPUT);
  pinMode(PIN_BTN_LIGHT, INPUT_PULLUP);
  pinMode(PIN_BTN_EMERG, INPUT_PULLUP);
  pinMode(PIN_TRIG,      OUTPUT);
  pinMode(PIN_ECHO,      INPUT);

  pinMode(PIN_RELAY_FAN,   OUTPUT);
  pinMode(PIN_RELAY_LIGHT, OUTPUT);
  pinMode(PIN_LED_MOTION,  OUTPUT);
  pinMode(PIN_LED_RED,     OUTPUT);
  pinMode(PIN_LED_GREEN,   OUTPUT);

  garageServo.attach(PIN_SERVO);
  garageServo.write(0);

  // Početno stanje - zelena LED upaljena (nema emergencija)
  digitalWrite(PIN_LED_GREEN, HIGH);
  digitalWrite(PIN_LED_RED,   LOW);

  Serial.println("STATUS:READY");
}

// LOOP 
void loop() {
  readSensors();
  handleSerial();
  handleButtons();

  if (!emergency) {
    handleVentilation();
    handleLighting();
    handleMotion();
    handleGarage();
  } else {
    handleEmergency();
  }

  sendMeasurements();
}

// ČITANJE SENZORA 
void readSensors() {
  // LM35: 10mV/°C, referenca 5V
  int rawTemp = analogRead(PIN_LM35);
  temperature = (rawTemp * 5.0 / 1023.0) * 100.0;

  // Foto otpornik: manji ADC = više svetla (zavisi od kola)
  int rawLight = analogRead(PIN_PHOTO);
  lightPercent = map(rawLight, 0, 1023, 100, 0);

  // PIR
  pirDetected = digitalRead(PIN_PIR);

  // Ultrazvučni senzor HC-SR04
  digitalWrite(PIN_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PIN_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_TRIG, LOW);
  long duration = pulseIn(PIN_ECHO, HIGH, 30000);
  distanceCm = duration / 58.0;
}

//  SERIJSKA KOMUNIKACIJA 
void handleSerial() {
  if (Serial.available() > 0) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();

    if      (cmd == "VEN_ON")     { ventAuto = true;    Serial.println("ACK:VEN_ON"); }
    else if (cmd == "VEN_OFF")    { ventAuto = false;   setFan(false); Serial.println("ACK:VEN_OFF"); }
    else if (cmd == "LIGHT_ON")   { lightAuto = true;   Serial.println("ACK:LIGHT_ON"); }
    else if (cmd == "LIGHT_OFF")  { lightAuto = false;  setLight(false); Serial.println("ACK:LIGHT_OFF"); }
    else if (cmd == "PIR_ON")     { pirAuto = true;     Serial.println("ACK:PIR_ON"); }
    else if (cmd == "PIR_OFF")    { pirAuto = false;    setMotionLed(false); Serial.println("ACK:PIR_OFF"); }
    else if (cmd == "GARAGE_ON")  { garageAuto = true;  Serial.println("ACK:GARAGE_ON"); }
    else if (cmd == "GARAGE_OFF") { garageAuto = false; setGarage(false); Serial.println("ACK:GARAGE_OFF"); }
    else if (cmd == "EMERG_OFF")  { deactivateEmergency(); }
  }
}

//  DUGMAD 
// Detektuje samo silaznu ivicu (HIGH->LOW) da bi se sprecilo visestruko okidanje na jedno stiskanje.
void handleButtons() {
  bool curBtnLight = digitalRead(PIN_BTN_LIGHT);
  if (curBtnLight == LOW && prevBtnLight == HIGH && (millis() - lastBtnLight > DEBOUNCE_MS)) {
    lastBtnLight = millis();
    lightAuto = false;       // gasi auto mod
    setLight(!lightOn);
  }
  prevBtnLight = curBtnLight;

  bool curBtnEmerg = digitalRead(PIN_BTN_EMERG);
  if (curBtnEmerg == LOW && prevBtnEmerg == HIGH && (millis() - lastBtnEmerg > DEBOUNCE_MS)) {
    lastBtnEmerg = millis();
    if (!emergency) activateEmergency();
  }
  prevBtnEmerg = curBtnEmerg;
}

// VENTILACIJA 
void handleVentilation() {
  if (!ventAuto) return;

  if (!fanOn && temperature > TEMP_HIGH) {
    setFan(true);
  } else if (fanOn && temperature < TEMP_LOW) {
    setFan(false);
  }
}

//  OSVETLJENJE 
void handleLighting() {
  if (!lightAuto) return;
  if (pirAuto) return;  // PIR mod ima prioritet

  if (lightPercent < LIGHT_THRESHOLD) {
    setLight(true);
  } else {
    setLight(false);
  }
}

// DETEKCIJA POKRETA 
void handleMotion() {
  if (!pirAuto) return;

  // Gasi light auto mod
  if (lightAuto) { lightAuto = false; setLight(false); }

  if (pirDetected) {
    motionTimer = millis();
    if (!motionActive) {
      motionActive = true;
      // Obaveštenje Pythonu da je pokret detektovan
      Serial.println("EVENT:MOTION");
    }
    setMotionLed(true);
  } else if (motionActive && (millis() - motionTimer > MOTION_LED_TIME)) {
    motionActive = false;
    setMotionLed(false);
  }
}

//  GARAŽA 
void handleGarage() {
  if (!garageAuto) return;

  bool shouldOpen = (distanceCm > 0 && distanceCm < DIST_THRESHOLD);
  if (shouldOpen != garageOpen) {
    bool prevOpen = garageOpen;
    setGarage(shouldOpen);
    if (!prevOpen && garageOpen) {
      Serial.println("EVENT:GARAGE_OPEN");
    }
  }
}

//  EMERGENCY 
void activateEmergency() {
  emergency = true;
  // Gasi sve sisteme
  setFan(false);
  setLight(false);
  setMotionLed(false);
  setGarage(false);
  ventAuto  = false;
  lightAuto = false;
  garageAuto = false;
  // Pali PIR mod
  pirAuto = true;
  motionActive = false;
  // LED indikacija
  digitalWrite(PIN_LED_GREEN, LOW);
  digitalWrite(PIN_LED_RED,   HIGH);
  Serial.println("EVENT:EMERGENCY");
}

void deactivateEmergency() {
  emergency = false;
  pirAuto   = false;
  motionActive = false;
  setMotionLed(false);
  digitalWrite(PIN_LED_RED,   LOW);
  digitalWrite(PIN_LED_GREEN, HIGH);
  Serial.println("ACK:EMERG_OFF");
}

// Tokom uzbune aktivan je samo PIR mod, svaki novi pokret salje EVENT:MOTION Pythonu
void handleEmergency() {
  // Samo PIR je aktivan tokom uzbune
  if (pirDetected) {
    motionTimer = millis();
    if (!motionActive) {
      motionActive = true;
      Serial.println("EVENT:MOTION");
    }
    setMotionLed(true);
  } else if (motionActive && (millis() - motionTimer > MOTION_LED_TIME)) {
    motionActive = false;
    setMotionLed(false);
  }
}

//  SLANJE MERENJA 
void sendMeasurements() {
  if (millis() - lastSendTime < SEND_INTERVAL) return;
  lastSendTime = millis();

  // Format: DATA:temp,light,pir,distance,fan,lightState,garage,emergency
  Serial.print("DATA:");
  Serial.print(temperature, 1); Serial.print(",");
  Serial.print(lightPercent);   Serial.print(",");
  Serial.print(pirDetected ? 1 : 0); Serial.print(",");
  Serial.print(distanceCm, 1);  Serial.print(",");
  Serial.print(fanOn ? 1 : 0);  Serial.print(",");
  Serial.print(lightOn ? 1 : 0); Serial.print(",");
  Serial.print(garageOpen ? 1 : 0); Serial.print(",");
  Serial.println(emergency ? 1 : 0);
}

// HELPER FUNKCIJE
void setFan(bool on) {
  fanOn = on;
  digitalWrite(PIN_RELAY_FAN, on ? HIGH : LOW);
}

void setLight(bool on) {
  lightOn = on;
  digitalWrite(PIN_RELAY_LIGHT, on ? HIGH : LOW);
}

void setMotionLed(bool on) {
  motionLedOn = on;
  digitalWrite(PIN_LED_MOTION, on ? HIGH : LOW);
}

void setGarage(bool open) {
  garageOpen = open;
  garageServo.write(open ? 90 : 0);
}
