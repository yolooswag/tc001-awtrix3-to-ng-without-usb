// TC001 stager (stage 2 of the AWTRIX 3 -> NG self-flash).
// Serial 460800 commands:
//   info | dump | reboot
//   put <len>                 receive <len> bytes (multiple of 4096) into the parking area 0x250000
//   crc <hexaddr> <len>       CRC32 of a flash range (same value as zlib.crc32)
//   rehearse <hexdst> <len> [repeat]   RAM-only copy parking -> scratch area (0x150000..0x250000), then reset
//   install <len> <crchex> DRY|YES   validate the parked NG image, YES = overwrite bootloader/table/app
// Recovery: join Wi-Fi "TC001-RECOVERY" (pw 12345678), open http://192.168.4.1/ and upload a firmware.
#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include <Update.h>
#include <esp_crc.h>
#include <esp_flash.h>
#include <esp_ota_ops.h>
#include <esp_partition.h>
#include "soc/rtc_cntl_reg.h"
#include "soc/timer_group_reg.h"
extern "C" {
#include "esp32/rom/spi_flash.h"
#include "esp_rom_uart.h"
#include "spi_flash_chip_driver.h"
void spi_flash_disable_interrupts_caches_and_other_cpu(void);
}

static WebServer web(80);
static const uint32_t FLASH_BYTES = 0x400000;  // TC001: 4 MB
static const uint32_t PARK = 0x250000;         // NG image parking area, ends before coredump at 0x3F0000
static const uint32_t PARK_MAX = 0x1A0000;     // largest image the parking area holds

// ---------- RAM-only copy engine: no flash-resident code or data after the cache is switched off ----------
struct Seg { uint32_t src, dst, len; };
static Seg gSegs[8];
static int gN = 0;
static uint32_t gBuf[1024], gBuf2[1024];  // 4 KB each, in DRAM

static inline __attribute__((always_inline)) void IRAM_ATTR dbg(char c) { esp_rom_uart_tx_one_char((uint8_t)c); }
static inline __attribute__((always_inline)) void IRAM_ATTR dbgHex(uint32_t v) { dbg(v < 10 ? '0' + v : 'a' + v - 10); }

static void IRAM_ATTR __attribute__((noreturn, noinline, optimize("no-tree-loop-distribute-patterns"))) runCopyAndReset() {
  spi_flash_disable_interrupts_caches_and_other_cpu();
  // watchdogs off: the copy runs ~30 s with interrupts disabled
  REG_WRITE(TIMG_WDTWPROTECT_REG(0), TIMG_WDT_WKEY_VALUE);
  REG_WRITE(TIMG_WDTCONFIG0_REG(0), 0);
  REG_WRITE(TIMG_WDTWPROTECT_REG(0), 0);
  REG_WRITE(TIMG_WDTWPROTECT_REG(1), TIMG_WDT_WKEY_VALUE);
  REG_WRITE(TIMG_WDTCONFIG0_REG(1), 0);
  REG_WRITE(TIMG_WDTWPROTECT_REG(1), 0);
  REG_WRITE(RTC_CNTL_WDTWPROTECT_REG, RTC_CNTL_WDT_WKEY_VALUE);
  REG_WRITE(RTC_CNTL_WDTCONFIG0_REG, 0);
  REG_WRITE(RTC_CNTL_WDTWPROTECT_REG, 0);
  dbg('A');
  dbg('B');  // esp_rom_spiflash_unlock() hangs on this chip and is not needed: normal esp_flash writes work
  int shown = 0;
  esp_flash_t *c = esp_flash_default_chip;
  const spi_flash_chip_t *d = c->chip_drv;
  for (int i = 0; i < gN; i++) {
    for (uint32_t off = 0; off < gSegs[i].len; off += 4096) {
      for (int tries = 0; tries < 4; tries++) {
        if (shown < 2) dbg('1');
        // chip driver table lives in DRAM and its functions in IRAM: these are the calls esp_flash makes with the cache off
        uint32_t r1 = d->read(c, gBuf, gSegs[i].src + off, 4096) != 0;
        if (shown < 2) dbg('2');
        uint32_t r2 = d->erase_sector(c, gSegs[i].dst + off) != 0;
        if (shown < 2) dbg('3');
        uint32_t r3 = d->write(c, gBuf, gSegs[i].dst + off, 4096) != 0;
        if (shown < 2) dbg('4');
        uint32_t r4 = d->read(c, gBuf2, gSegs[i].dst + off, 4096) != 0;
        bool same = true;
        for (int k = 0; k < 1024; k++) if (gBuf[k] != gBuf2[k]) { same = false; break; }
        if (shown < 6 || !same) { dbg('r'); dbgHex(r1); dbgHex(r2); dbgHex(r3); dbgHex(r4); dbg(same ? '=' : '!'); shown++; }
        if (same && !r1 && !r2 && !r3 && !r4) break;  // any driver error means retry
      }
    }
  }
  dbg('Z');
  SET_PERI_REG_MASK(RTC_CNTL_OPTIONS0_REG, RTC_CNTL_SW_SYS_RST);
  while (true) {}
}

static void quiesceAndCopy() {
  Serial.print("COPY-START\n");
  Serial.flush();
#ifndef NO_WIFI
  web.stop();
  WiFi.mode(WIFI_OFF);
#endif
  delay(200);
  runCopyAndReset();
}

// ---------- normal-code helpers ----------
static uint32_t flashCrc(uint32_t addr, uint32_t len) {
  static uint8_t b[4096];
  uint32_t c = 0;
  for (uint32_t o = 0; o < len; o += 4096) {
    uint32_t n = min<uint32_t>(4096, len - o);
    int tries = 0;
    while (esp_flash_read(NULL, b, addr + o, n) != ESP_OK && ++tries < 5) delay(1);
    if (tries >= 5) return 0;  // unreadable: callers treat 0 as a mismatch
    c = esp_crc32_le(c, b, n);
    if ((o & 0xFFFF) == 0) delay(1);  // let idle/WiFi tasks run on long ranges
  }
  return c;
}

static void printInfo() {
  uint32_t size = 0;
  esp_flash_get_size(NULL, &size);
  Serial.printf("\n== TC001 STAGER ==\nflash size: %u\n", size);
  const esp_partition_t *run = esp_ota_get_running_partition();
  Serial.printf("running: %s @0x%06x size 0x%06x\n", run->label, run->address, run->size);
  esp_partition_iterator_t it = esp_partition_find(ESP_PARTITION_TYPE_ANY, ESP_PARTITION_SUBTYPE_ANY, NULL);
  for (; it; it = esp_partition_next(it)) {
    const esp_partition_t *p = esp_partition_get(it);
    Serial.printf("part %-10s type=%d sub=0x%02x @0x%06x size 0x%06x\n", p->label, p->type, p->subtype, p->address, p->size);
  }
  esp_partition_iterator_release(it);
}

static void dumpFlash() {
  static uint8_t buf[4096];
  Serial.printf("\nDUMP-BEGIN %u\n", FLASH_BYTES);
  for (uint32_t a = 0; a < FLASH_BYTES; a += sizeof(buf)) {
    esp_flash_read(NULL, buf, a, sizeof(buf));
    Serial.write(buf, sizeof(buf));
    delay(0);
  }
  Serial.print("\nDUMP-END\n");
}

// true if [addr, addr+len) overlaps the app slot this firmware runs from
static bool overlapsRunning(uint32_t addr, uint32_t len) {
  const esp_partition_t *r = esp_ota_get_running_partition();
  uint32_t used = (ESP.getSketchSize() + 0x2000) & ~0xFFFu;  // real code size plus margin, not the whole slot
  return addr < r->address + used && r->address < addr + len;
}

static void cmdPut(uint32_t len) {
  static uint8_t b[4096];
  if (len == 0 || len % 4096 || len > PARK_MAX) { Serial.print("ERR bad length\n"); return; }
  if (overlapsRunning(PARK, len)) { Serial.print("ERR parking area overlaps the running slot\n"); return; }
  Serial.print("READY\n");
  for (uint32_t o = 0; o < len; o += 4096) {
    if (Serial.readBytes(b, 4096) != 4096) { Serial.print("\nERR timeout\n"); return; }
    if (esp_flash_erase_region(NULL, PARK + o, 4096) != ESP_OK || esp_flash_write(NULL, b, PARK + o, 4096) != ESP_OK) {
      Serial.print("\nERR flash\n");
      return;
    }
    Serial.write('.');
  }
  Serial.print("\nPUT-DONE\n");
}

static void cmdRehearse(uint32_t dst, uint32_t len, uint32_t repeat) {
  if (len == 0 || len % 4096 || dst % 4096 || dst < 0x150000 || dst + len > PARK) { Serial.print("ERR bad range\n"); return; }
  if (overlapsRunning(dst, len)) { Serial.print("ERR range overlaps the running slot\n"); return; }
  gN = repeat < 1 ? 1 : (repeat > 8 ? 8 : repeat);  // repeat the same copy to rehearse the full install duration
  for (int i = 0; i < gN; i++) gSegs[i] = {PARK, dst, len};
  quiesceAndCopy();
}

static void cmdInstall(uint32_t len, uint32_t crc, bool yes) {
  static uint8_t h[2];
  if (len < 0x20000 || len % 4096 || len > PARK_MAX) { Serial.print("ERR bad length\n"); return; }
  if (flashCrc(PARK, len) != crc) { Serial.print("ERR crc mismatch: image not intact\n"); return; }
  esp_flash_read(NULL, h, PARK + 0x1000, 1);
  bool bootOk = h[0] == 0xE9;
  esp_flash_read(NULL, h, PARK + 0x8000, 2);
  bool tableOk = h[0] == 0xAA && h[1] == 0x50;
  esp_flash_read(NULL, h, PARK + 0x10000, 1);
  bool appOk = h[0] == 0xE9;
  Serial.printf("image checks: bootloader=%d table=%d app=%d\n", bootOk, tableOk, appOk);
  if (!(bootOk && tableOk && appOk)) { Serial.print("ERR image layout wrong\n"); return; }
  // order: app first, then otadata, then partition table + nvs area, bootloader last (smallest window)
  gSegs[0] = {PARK + 0x10000, 0x10000, len - 0x10000};
  gSegs[1] = {PARK + 0xE000, 0xE000, 0x2000};
  gSegs[2] = {PARK + 0x8000, 0x8000, 0x6000};
  gSegs[3] = {PARK + 0x1000, 0x1000, 0x7000};
  gN = 4;
  if (!yes) { Serial.print("INSTALL-DRY-OK\n"); return; }
  quiesceAndCopy();
}

static void handleUploadChunk() {
  HTTPUpload &u = web.upload();
  if (u.status == UPLOAD_FILE_START) Update.begin(UPDATE_SIZE_UNKNOWN);
  else if (u.status == UPLOAD_FILE_WRITE) Update.write(u.buf, u.currentSize);
  else if (u.status == UPLOAD_FILE_END) Update.end(true);
}

void setup() {
  Serial.setRxBufferSize(16384);
  Serial.begin(460800);
  Serial.setTimeout(5000);
#ifndef NO_WIFI
  WiFi.softAP("TC001-RECOVERY", "12345678");
  web.on("/", HTTP_GET, [] {
    web.send(200, "text/html",
             "<form method=POST action=/update enctype=multipart/form-data>"
             "<input type=file name=fw><input type=submit value=Upload></form>");
  });
  web.on("/update", HTTP_POST, [] {
    web.send(200, "text/plain", Update.hasError() ? "FAILED" : "OK, rebooting");
    delay(500);
    ESP.restart();
  }, handleUploadChunk);
  web.begin();
#endif
  delay(1500);
  printInfo();
}

void loop() {
#ifndef NO_WIFI
  web.handleClient();
#endif
  if (!Serial.available()) return;
  String c = Serial.readStringUntil('\n');
  c.trim();
  unsigned a = 0, b = 0, r = 1;
  char w[8] = {0};
  if (c == "info") printInfo();
  else if (c == "dump") dumpFlash();
  else if (c == "reboot") ESP.restart();
  else if (sscanf(c.c_str(), "put %u", &a) == 1) cmdPut(a);
  else if (sscanf(c.c_str(), "crc %x %u", &a, &b) == 2) Serial.printf("CRC %08x\n", flashCrc(a, b));
  else if (sscanf(c.c_str(), "rehearse %x %u %u", &a, &b, &r) >= 2) cmdRehearse(a, b, r);
  else if (sscanf(c.c_str(), "install %u %x %7s", &a, &b, w) == 3) cmdInstall(a, b, strcmp(w, "YES") == 0);
  else if (c.length()) Serial.print("ERR unknown command\n");
}
