/*
  Water Quality Monitor - Arduino node
  ------------------------------------
  Educational monitoring prototype. NOT a certified water-safety instrument.

  Platform : Arduino UNO R3
  Sensors  : analog pH module   (A0)
             analog TDS sensor  (A1)
             analog turbidity   (A2)
             DS18B20 waterproof temperature sensor (D2)
             optional float switch for low water level (D3)
  Outputs  : green LED (D4), red LED (D5), active buzzer driver (D6)
  Input    : buzzer mute button (D7, to GND, internal pull-up)

  How it works
    - Every SAMPLE_MS the node measures each analog channel (median of 15 reads)
      and prints ONE line of JSON on the USB serial port (115200 baud):
        {"v":1,"t":24.50,"ph_v":2.503,"tds_v":0.512,"turb_v":4.198,"lvl":1}
      Only raw VOLTAGES are sent. The Python server converts them to pH, ppm and
      NTU and applies the calibration, so you never need to re-flash to calibrate.
    - The server sends back one character every ~2 s:
        '0' = all OK, '1' = sensor fault, '2' = alarm (value out of limits)
    - Local indication:
        OK          green LED on
        SENSOR FAULT red LED blinks fast
        ALARM       red LED on + buzzer beeping (mute button silences it 10 min)
        NO LINK     red LED blinks slowly (no status from the server for 15 s,
                    for example the PC is off or the USB cable is unplugged)

  Libraries (Arduino Library Manager): OneWire, DallasTemperature

  License: MIT
*/

#include <OneWire.h>
#include <DallasTemperature.h>

// ====================== USER SETTINGS ======================
const float ADC_REF_V = 5.0;            // measure your 5V pin; USB power is often 4.7-4.9 V
const bool  USE_LEVEL_SWITCH = false;   // set true if a float switch is wired to D3
const uint8_t LEVEL_OK_STATE = LOW;     // pin level when the water level is OK

const unsigned long SAMPLE_MS       = 2000UL;
const unsigned long LINK_TIMEOUT_MS = 15000UL;
const unsigned long MUTE_MS         = 600000UL;   // 10 minutes
// ===========================================================

// Pin assignment
const uint8_t PIN_PH     = A0;
const uint8_t PIN_TDS    = A1;
const uint8_t PIN_TURB   = A2;
const uint8_t PIN_TEMP   = 2;
const uint8_t PIN_LEVEL  = 3;
const uint8_t PIN_GREEN  = 4;
const uint8_t PIN_RED    = 5;
const uint8_t PIN_BUZZER = 6;
const uint8_t PIN_MUTE   = 7;

const uint8_t MEDIAN_N = 15;

OneWire oneWire(PIN_TEMP);
DallasTemperature sensors(&oneWire);

float tempC = 0.0;
bool  tempValid = false;

char          hostStatus = '0';
bool          linkSeen = false;
unsigned long lastCmdAt = 0;

bool          muteActive = false;
unsigned long muteStart = 0;

unsigned long lastSample = 0;

// ---------- analog helpers ----------
float readVoltageMedian(uint8_t pin) {
  int s[MEDIAN_N];
  for (uint8_t i = 0; i < MEDIAN_N; i++) {
    s[i] = analogRead(pin);
    delay(2);
  }
  for (uint8_t i = 1; i < MEDIAN_N; i++) {          // insertion sort
    int key = s[i];
    int j = i - 1;
    while (j >= 0 && s[j] > key) { s[j + 1] = s[j]; j--; }
    s[j + 1] = key;
  }
  return s[MEDIAN_N / 2] * ADC_REF_V / 1023.0;
}

// ---------- temperature (non-blocking) ----------
void tempTask() {
  static unsigned long requestedAt = 0;
  static bool pending = false;
  if (!pending) {
    sensors.requestTemperatures();
    requestedAt = millis();
    pending = true;
  } else if (millis() - requestedAt >= 800) {      // 12-bit conversion = 750 ms
    float t = sensors.getTempCByIndex(0);
    pending = false;
    // -127 = sensor not found, 85.0 = power-on reset value (no real conversion yet)
    tempValid = (t != DEVICE_DISCONNECTED_C) && (t != 85.0) && t > -55.0 && t < 125.0;
    if (tempValid) tempC = t;
  }
}

// ---------- commands from the server ----------
void readHostCommands() {
  while (Serial.available() > 0) {
    char c = Serial.read();
    if (c == '0' || c == '1' || c == '2') {
      hostStatus = c;
      lastCmdAt = millis();
      linkSeen = true;
    }
  }
}

// ---------- mute button ----------
void buttonTask() {
  static bool lastLevel = HIGH;
  static unsigned long changedAt = 0;
  bool level = digitalRead(PIN_MUTE);
  if (level != lastLevel && millis() - changedAt > 50) {
    changedAt = millis();
    lastLevel = level;
    if (level == LOW) {                             // pressed
      if (muteActive) {
        muteActive = false;                         // press again to un-mute
      } else {
        muteActive = true;
        muteStart = millis();
      }
    }
  }
}

// ---------- LEDs and buzzer ----------
void updateOutputs() {
  unsigned long now = millis();
  if (muteActive && (now - muteStart >= MUTE_MS)) muteActive = false;

  bool linkOk = linkSeen && (now - lastCmdAt < LINK_TIMEOUT_MS);
  bool green = false, red = false, buzz = false;

  if (!linkOk) {
    red = ((now / 500) % 2) == 0;                   // slow blink: no link to the server
  } else if (hostStatus == '2') {
    red = true;                                     // alarm
    buzz = !muteActive && (((now / 1000) % 2) == 0);
  } else if (hostStatus == '1') {
    red = ((now / 125) % 2) == 0;                   // fast blink: sensor fault
  } else {
    green = true;                                   // all OK
  }

  digitalWrite(PIN_GREEN, green ? HIGH : LOW);
  digitalWrite(PIN_RED, red ? HIGH : LOW);
  digitalWrite(PIN_BUZZER, buzz ? HIGH : LOW);
}

// ---------- measurement + serial output ----------
void sendSample() {
  float phV   = readVoltageMedian(PIN_PH);
  float tdsV  = readVoltageMedian(PIN_TDS);
  float turbV = readVoltageMedian(PIN_TURB);
  bool levelOk = !USE_LEVEL_SWITCH || (digitalRead(PIN_LEVEL) == LEVEL_OK_STATE);

  Serial.print(F("{\"v\":1,\"t\":"));
  if (tempValid) Serial.print(tempC, 2); else Serial.print(F("null"));
  Serial.print(F(",\"ph_v\":"));   Serial.print(phV, 3);
  Serial.print(F(",\"tds_v\":"));  Serial.print(tdsV, 3);
  Serial.print(F(",\"turb_v\":")); Serial.print(turbV, 3);
  Serial.print(F(",\"lvl\":"));    Serial.print(levelOk ? 1 : 0);
  Serial.println(F("}"));
}

// ---------- setup / loop ----------
void setup() {
  pinMode(PIN_LEVEL, INPUT_PULLUP);
  pinMode(PIN_GREEN, OUTPUT);
  pinMode(PIN_RED, OUTPUT);
  pinMode(PIN_BUZZER, OUTPUT);
  pinMode(PIN_MUTE, INPUT_PULLUP);
  digitalWrite(PIN_BUZZER, LOW);

  Serial.begin(115200);
  sensors.begin();
  sensors.setWaitForConversion(false);
  Serial.println(F("# water-quality-node ready"));   // lines starting with # are ignored by the server
}

void loop() {
  tempTask();
  readHostCommands();
  buttonTask();
  updateOutputs();

  if (millis() - lastSample >= SAMPLE_MS) {
    lastSample = millis();
    sendSample();
  }
}
