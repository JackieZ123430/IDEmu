// Probe, not used at boot: a guest-side HDLC responder on a pty. Run inc-srv with --serial=<its slave> to watch the IOC link come up.
// Written from scratch; build like the other src/mgu22 programs (freestanding aarch64, crt.c).
// scratch: HDLC responder on a pty, logs decoded frames
typedef unsigned long ul; typedef unsigned char u8; typedef unsigned short u16;
extern int printf(const char *, ...); extern int fflush(void *); extern void *stdout;
extern int open(const char *, int, ...); extern long read(int, void *, ul); extern long write(int, const void *, ul);
extern int grantpt(int); extern int unlockpt(int); extern char *ptsname(int); extern int usleep(unsigned);
extern int tcgetattr(int, void *); extern int tcsetattr(int, int, void *); extern void cfmakeraw(void *);
static u16 crc(const u8 *d, int n) { u16 c = 0xffff; while (n--) { c ^= *d++; for (int i = 0; i < 8; i++) c = (c & 1) ? (c >> 1) ^ 0x8408 : c >> 1; } return c ^ 0xffff; }
static int M;
static void send(const u8 *f, int n) { u8 o[600]; int k = 0; u8 t[300]; for (int i = 0; i < n; i++) t[i] = f[i]; u16 c = crc(t, n); t[n] = c & 255; t[n + 1] = c >> 8;
  o[k++] = 0x7e; for (int i = 0; i < n + 2; i++) { if (t[i] == 0x7e || t[i] == 0x7d) { o[k++] = 0x7d; o[k++] = t[i] ^ 0x20; } else o[k++] = t[i]; } o[k++] = 0x7e; write(M, o, k); }
int main(void) {
  M = open("/dev/ptmx", 2); grantpt(M); unlockpt(M); char t[256]; tcgetattr(M, t); cfmakeraw(t); tcsetattr(M, 0, t);
  printf("SLAVE %s\n", ptsname(M)); fflush(stdout);
  u8 b[512], f[600]; int fl = 0, esc = 0, vr = 0, vs = 0;
  for (;;) { long n = read(M, b, sizeof b); if (n <= 0) { usleep(10000); continue; }
    for (long i = 0; i < n; i++) { u8 c = b[i];
      if (c == 0x7e) { if (fl >= 4) { u16 g = crc(f, fl - 2), h = f[fl - 2] | f[fl - 1] << 8; u8 ct = f[1];
          printf("F a=%02x c=%02x %s len=%d:", f[0], ct, g == h ? "ok" : "BADCRC", fl - 4); for (int j = 2; j < fl - 2; j++) printf(" %02x", f[j]); printf("\n"); fflush(stdout);
          if (ct == 0x2f || ct == 0x3f) { u8 u[2] = { f[0], 0x73 }; send(u, 2); vr = 0; vs = 0; printf("-> UA\n"); }
          else if (!(ct & 1)) { int ns = (ct >> 1) & 7; if (ns == vr) vr = (vr + 1) & 7; u8 r[2] = { f[0], (u8)(0x01 | vr << 5) }; send(r, 2); }
        } fl = 0; esc = 0; continue; }
      if (c == 0x7d) { esc = 1; continue; } if (esc) { c ^= 0x20; esc = 0; } if (fl < 590) f[fl++] = c; } }
}
