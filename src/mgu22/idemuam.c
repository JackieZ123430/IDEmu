// idemuam: gerenciador de áudio mínimo do iDrive 8 (interfaces GENIVI AudioManager sobre SOME/IP). A imagem só traz os clientes; o servidor roda em outro
// lugar do carro. Fica entre o HMI (CommandControl: listas, connect, volume) e os domínios de áudio (RoutingControlObserver: registerDomain/registerSource;
// RoutingControl: asyncConnect, asyncSetSourceState). As fontes de fábrica e as saídas vêm da tabela local (tools/mgu/gen_audio.py a gera da imagem do usuário).
// Não produz som: só decide quem está conectado. Protocolo local do vsomeip 3.5 igual ao de src/mgu/fakesvc.c, com conexões mantidas abertas (ordem dos eventos).
// Uso: idemuam [tabela] (padrão /idemu/audio.tab). Linhas: "S <id> <domínio> <classe> <formatos> <nome>" fonte; "D <id> <domínio> <formatos> <propriedade de estado> <nome>" saída interna de um domínio;
// "A <id> <id da fonte> <nome>" número com que o HMI pede uma fonte que o domínio conhece por outro (depois da linha S dela);
// "C <id> <nome>" classe de fonte; "P <tipo> <valor>" propriedade do sistema; "T" registra o corpo dos pedidos.
typedef unsigned char u8; typedef unsigned short u16; typedef unsigned int u32; typedef unsigned long size_t; typedef long ssize_t; typedef short i16;
extern int socket(int,int,int); extern int connect(int,const void*,u32); extern int bind(int,const void*,u32); extern int listen(int,int); extern int accept(int,void*,void*);
extern ssize_t read(int,void*,size_t); extern ssize_t write(int,const void*,size_t); extern int close(int); extern int poll(void*,unsigned long,int); extern void *signal(int,void*);
extern int unlink(const char*); extern int chmod(const char*,u32); extern int fprintf(void*,const char*,...); extern void *stderr; extern int snprintf(char*,size_t,const char*,...);
extern void *memcpy(void*,const void*,size_t); extern void *memmove(void*,const void*,size_t); extern void *memset(void*,int,size_t); extern size_t strlen(const char*);
extern int strcmp(const char*,const char*); extern int open(const char*,int,...); extern long strtol(const char*,char**,int); extern long time(long*);
#define LOG(...) fprintf(stderr, "[am] " __VA_ARGS__)
#define SOCKDIR "/var/run/someip/"
#define HL 9
#define NCONN 64
enum { CMD = 0xb020, RC = 0xb021, OBS = 0xb022 };                             // CommandControl, RoutingControl, RoutingControlObserver
enum { E_OK = 0, E_NON_EXISTENT = 8 }; enum { SS_ON = 1, SS_OFF = 2 }; enum { CONNECTING = 1, CONNECTED = 2, DISCONNECTING = 3, DISCONNECTED = 4 };

static int rm = -1, lsn = -1, registered; static u16 me, sess = 1;
struct pf { int fd; short ev, rev; };

// ---- quadros locais
static int unix_connect(const char *path) {
  int s = socket(1, 1, 0); struct { u16 f; char p[108]; } a; memset(&a, 0, sizeof a); a.f = 1; memcpy(a.p, path, strlen(path));
  if (connect(s, &a, sizeof a)) { close(s); return -1; } return s;
}
static int wr(int fd, const u8 *s, size_t n) { while (n) { ssize_t r = write(fd, s, n); if (r <= 0) return -1; s += r; n -= r; } return 0; }
static void le16(u8 *p, u16 v) { p[0] = v; p[1] = v >> 8; }
static u16 rl16(const u8 *p) { return p[0] | p[1] << 8; }
static int frame(int fd, u8 cmd, u16 client, const u8 *pl, u32 n) {
  static u8 b[70000]; static const u8 st[4] = {0x67,0x37,0x6d,0x07}, en[4] = {0x07,0x6d,0x37,0x67}; if (n > sizeof b - 32) return -1;
  memcpy(b, st, 4); b[4] = cmd; b[5] = b[6] = 0; le16(b + 7, client); memcpy(b + 9, &n, 4); if (n) memcpy(b + 13, pl, n); memcpy(b + 13 + n, en, 4); return wr(fd, b, 17 + n);
}
static int hello(int fd, u16 id) { u8 b[9] = {id & 255, id >> 8, 6, '(', 'n', 'o', 'n', 'e', ')'}; return wr(fd, b, 9); }
static struct { u16 id; int fd; } peer[NCONN]; static int npeer;
static int to_peer(u16 id, u8 cmd, const u8 *pl, u32 n) {                     // uma conexão por cliente; reabre uma vez se ele reiniciou
  int i; for (i = 0; i < npeer && peer[i].id != id; i++) ; if (i == npeer) { if (npeer == NCONN) return -1; peer[npeer].id = id; peer[npeer++].fd = -1; }
  for (int k = 0; k < 2; k++) {
    if (peer[i].fd < 0) { char p[64]; snprintf(p, sizeof p, SOCKDIR "vsomeip-%x", id); if ((peer[i].fd = unix_connect(p)) < 0) return -1; hello(peer[i].fd, me); }
    if (!frame(peer[i].fd, cmd, me, pl, n)) return 0; close(peer[i].fd); peer[i].fd = -1;
  }
  return -1;
}

// ---- mensagens SOME/IP: inteiros big-endian; texto = tamanho u32, BOM, bytes, zero; lista = tamanho em bytes u32
static u8 ob[65536]; static u32 on;
static void p8(u8 v) { if (on < sizeof ob) ob[on++] = v; }
static void p16(u16 v) { p8(v >> 8); p8(v); }
static void p32(u32 v) { p16(v >> 16); p16(v); }
static void pstr(const char *s) { u32 n = strlen(s); p32(n + 4); p8(0xef); p8(0xbb); p8(0xbf); for (u32 i = 0; i <= n; i++) p8(s[i]); }
static u32 lbeg(void) { p32(0); return on; }
static void lend(u32 a) { u32 n = on - a; ob[a-4] = n >> 24; ob[a-3] = n >> 16; ob[a-2] = n >> 8; ob[a-1] = n; }
static void begin(void) { on = 22; }                                          // 6 do SEND + 16 do cabeçalho
static int emit(u16 to, u16 svc, u16 inst, u16 method, u16 client, u16 ss, u8 type) {
  u32 len = on - 14; u8 *o = ob + 6; le16(ob, inst); ob[2] = ob[3] = 0; le16(ob + 4, me);
  o[0] = svc >> 8; o[1] = svc; o[2] = method >> 8; o[3] = method; o[4] = len >> 24; o[5] = len >> 16; o[6] = len >> 8; o[7] = len; o[8] = client >> 8; o[9] = client;
  o[10] = ss >> 8; o[11] = ss; o[12] = 1; o[13] = 1; o[14] = type; o[15] = 0; return to_peer(to, 0x18, ob, on);
}
static const u8 *ip, *ie; static int bad;
static u8 g8(void) { if (ip >= ie) { bad = 1; return 0; } return *ip++; }
static u16 g16(void) { u16 a = g8() << 8; return a | g8(); }
static u32 g32(void) { u32 a = (u32)g16() << 16; return a | g16(); }
static void gstr(char *o, int max) { u32 n = g32(); if (n > (u32)(ie - ip)) { bad = 1; n = 0; } const u8 *s = ip; ip += n; int k = 0;
  if (n >= 3 && s[0] == 0xef && s[1] == 0xbb) { s += 3; n -= 3; } while (n-- && *s && k < max - 1) o[k++] = *s++; o[k] = 0; }

// ---- estado
struct pr { u16 type; i16 val; }; struct nc { u16 type; u8 st; i16 par; };
struct pt { int used, sink; u16 id, real, stp, dom, cls, reason, fmt[10]; u8 avail, visible, mute; i16 vol; char name[56]; struct pr sp[24]; struct nc nt[10]; int nfmt, nsp, nnt; };
static struct pt pts[160]; static struct { u16 id, client; char name[40]; } dom[12]; static int ndom;
static struct { u16 id; char name[40]; } cls[40]; static int ncls; static struct pr sysp[40]; static int nsys;
struct mc { u16 id, src, sink, isink; int st; long t; }; static struct mc mcs[32]; static u16 nextmc = 1;
enum { W_CON = 1, W_SINK, W_ON, UP, W_OFF, W_DIS };                           // espera ackConnect, ackSetSinkSoundProperty(estado), ackSetSourceState(ON), no ar, ackSetSourceState(OFF), ackDisconnect
static struct { u16 svc, grp, client; } sub[256]; static int nsub;

static struct pt *find(int sink, u16 id) { for (int i = 0; i < 160; i++) if (pts[i].used && pts[i].sink == sink && pts[i].id == id) return &pts[i]; return 0; }
static struct pt *findname(int sink, const char *n) { for (int i = 0; i < 160; i++) if (pts[i].used && pts[i].sink == sink && !strcmp(pts[i].name, n)) return &pts[i]; return 0; }
static struct pt *mk(int sink, u16 id) { struct pt *p = find(sink, id); if (!p) for (int i = 0; i < 160 && !p; i++) if (!pts[i].used) p = &pts[i]; if (p) { memset(p, 0, sizeof *p); p->used = 1; p->sink = sink; p->id = p->real = id; } return p; }
static u16 domclient(u16 id) { for (int i = 0; i < ndom; i++) if (dom[i].id == id) return dom[i].client; return 0; }

static void event(u16 svc, u16 ev, u16 grp) {                                 // o corpo já está em ob
  for (int i = 0; i < nsub; i++) if (sub[i].svc == svc && sub[i].grp == grp && emit(sub[i].client, svc, 1, ev, 0, sess, 0x02)) sub[i--] = sub[--nsub];
  if (!++sess) sess = 1;
}
static void put_mc(struct mc *m) { p16(m->id); p16(m->src); p16(m->sink); p16(0); p8(m->st == UP ? CONNECTED : m->st >= W_OFF ? DISCONNECTING : CONNECTING); }
static void put_mcs(void) { u32 a = lbeg(); for (int i = 0; i < 32; i++) if (mcs[i].st) put_mc(&mcs[i]); lend(a); }
static void ev_list(void) { begin(); put_mcs(); event(CMD, 0x8001, 1); }
static void ev_state(u16 id, u8 st) { begin(); p16(id); p8(st); event(CMD, 0x800a, 1); }
static void put_source(struct pt *p) { p16(p->id); pstr(p->name); p8(p->avail); p16(p->reason); p16(p->cls); }
static void put_sink(struct pt *p) { p16(p->id); pstr(p->name); p8(p->avail); p16(p->reason); p16(p->vol); p8(p->mute); p16(p->cls); }

// fonte que o domínio conhece: o HMI pede algumas por outro número (apelido, linha "A" da tabela)
static struct pt *realsrc(u16 id) { struct pt *p = find(0, id); return p && p->real != id ? find(0, p->real) : p; }
// ---- RoutingControl: pedidos ao domínio dono da fonte (a instância do serviço é o número do domínio)
static void rc_begin(u8 type, struct mc *m) { begin(); p8(type); p16(m->id); }
static int rc_send(u16 d, u16 method) { u16 c = domclient(d); if (!c) return -1; if (!++sess) sess = 1; return emit(c, RC, d, method, me, sess, 0x00); }
static void setstate(struct mc *m, u8 st) { struct pt *s = realsrc(m->src); rc_begin(3, m); p16(s ? s->id : 0); p8(st); if (!s || rc_send(s->dom, 12)) LOG("domínio da fonte %u sumiu\n", m->src); }
static int sinkstate(struct mc *m, u8 st) {                                   // a saída do domínio liga por uma propriedade de som (4º campo da linha D); 0 = não tem
  struct pt *s = realsrc(m->src), *k = find(1, m->isink); if (!s || !k || !k->stp) return 0; rc_begin(6, m); p16(k->id); p16(k->stp); p16(st); return !rc_send(s->dom, 8);
}
static void drop(struct mc *m) { u16 id = m->id; m->st = 0; ev_state(id, DISCONNECTED); begin(); p16(id); event(CMD, 0x8003, 1); ev_list(); LOG("conexão %u encerrada\n", id); }
static void stop(struct mc *m) { if (m->st >= W_OFF) return; m->st = W_OFF; m->t = time(0); ev_state(m->id, DISCONNECTING); setstate(m, SS_OFF); }
static void start(struct mc *m) {                                             // trecho dentro do domínio: a 1ª saída dele com formato em comum
  struct pt *s = realsrc(m->src), *k = 0; u16 f = 0; if (!s) { drop(m); return; }
  for (int i = 0; i < 160 && !k; i++) if (pts[i].used && pts[i].sink && pts[i].dom == s->dom) for (int a = 0; a < s->nfmt && !k; a++) for (int b = 0; b < pts[i].nfmt; b++) if (s->fmt[a] == pts[i].fmt[b]) { k = &pts[i]; f = s->fmt[a]; break; }
  m->t = time(0);
  if (!k) { m->st = W_ON; setstate(m, SS_ON); return; }
  m->isink = k->id; m->st = W_CON; rc_begin(1, m); p16(m->id); p16(s->id); p16(k->id); p16(f); rc_send(s->dom, 2); LOG("asyncConnect %u -> %u formato %u\n", s->id, k->id, f);
}
static void ack(u16 ev) {
  g8(); u16 h = g16(); struct mc *m = 0; for (int i = 0; i < 32; i++) if (mcs[i].st && mcs[i].id == h) m = &mcs[i];
  if (ev == 0x8001 || ev == 0x8002) g16(); u8 err = g8(); LOG("ack %04x conexão %u erro %u\n", ev, h, err); if (!m || bad) return; m->t = time(0);
  if (ev == 0x8001 && m->st == W_CON) { if (err) { drop(m); return; } if (sinkstate(m, SS_ON)) m->st = W_SINK; else { m->st = W_ON; setstate(m, SS_ON); } }
  else if (ev == 0x8009 && m->st == W_SINK) { if (err) { drop(m); return; } m->st = W_ON; setstate(m, SS_ON); }
  else if (ev == 0x800d && m->st == W_ON) { if (err) { drop(m); return; } m->st = UP; ev_state(m->id, CONNECTED); ev_list(); LOG("conexão %u no ar\n", h); }
  else if (ev == 0x800d && m->st == W_OFF) { struct pt *s = realsrc(m->src); if (!m->isink || !s) { drop(m); return; } m->st = W_DIS; sinkstate(m, SS_OFF); rc_begin(2, m); p16(m->id); rc_send(s->dom, 3); }
  else if (ev == 0x8002 && m->st == W_DIS) drop(m);
}
static void tick(void) { long t = time(0); for (int i = 0; i < 32; i++) if (mcs[i].st && mcs[i].st != UP && t - mcs[i].t > 8) { LOG("conexão %u sem resposta do domínio (etapa %d)\n", mcs[i].id, mcs[i].st); drop(&mcs[i]); } }

// ---- leitura de registerSource/registerSink
static int glist(int width) { int n = g32() / width; if (n > 100) { bad = 1; return 0; } return n; }
static void gprops(struct pt *p, int keep) { int n = glist(4); while (n--) { struct pr x; x.type = g16(); x.val = g16(); if (keep && p->nsp < 24) p->sp[p->nsp++] = x; } }
static void gnots(struct pt *p, int keep) { int n = glist(5); while (n--) { struct nc x; x.type = g16(); x.st = g8(); x.par = g16(); if (keep && p->nnt < 10) p->nt[p->nnt++] = x; } }
static struct pt *reg(int sink) {
  char nm[56]; u16 id = g16(), d = 0; if (!sink) d = g16(); gstr(nm, sizeof nm); if (sink) d = g16(); struct pt *p = mk(sink, id); if (!p) return 0;
  p->dom = d; memcpy(p->name, nm, sizeof nm); p->cls = g16(); if (!sink) g8(); p->vol = g16(); p->visible = g8(); p->avail = g8(); p->reason = g16(); p->mute = g8(); if (sink) p->vol = g16();
  gprops(p, 0); int n = glist(2); while (n--) { u16 f = g16(); if (p->nfmt < 10) p->fmt[p->nfmt++] = f; } gprops(p, 1); gnots(p, 1); gnots(p, 0);
  LOG("%s %u '%s' domínio %u classe %u disp %u/%u visível %u formatos %d%s\n", sink ? "saída" : "fonte", id, nm, d, p->cls, p->avail, p->reason, p->visible, p->nfmt, bad ? " (corpo não entendido)" : ""); return p;
}

// ---- pedidos recebidos; devolve 1 se há corpo de resposta em ob
static void props(struct pt *p) { u32 a = lbeg(); for (int i = 0; p && i < p->nsp; i++) { p16(p->sp[i].type); p16(p->sp[i].val); } lend(a); p8(p ? E_OK : E_NON_EXISTENT); }
static void nots(struct pt *p) { u32 a = lbeg(); for (int i = 0; p && i < p->nnt; i++) { p16(p->nt[i].type); p8(p->nt[i].st); p16(p->nt[i].par); } lend(a); p8(p ? E_OK : E_NON_EXISTENT); }
static void (*after)(void); static struct mc *amc; static struct pt *apt; static struct pr apr; static struct nc anc;       // eventos saem depois da resposta
static void a_conn(void) { begin(); put_mc(amc); event(CMD, 0x8002, 1); ev_state(amc->id, CONNECTING); ev_list(); start(amc); }
static void a_disc(void) { stop(amc); }
static void a_vol(void) { begin(); p16(apt->id); p16(apt->vol); event(CMD, 0x800f, 1); }
static void a_mute(void) { begin(); p16(apt->id); p8(apt->mute); event(CMD, 0x8010, 1); }
static void a_prop(void) { begin(); p16(apt->id); p16(apr.type); p16(apr.val); event(CMD, apt->sink ? 0x800b : 0x800c, 1); }
static void a_not(void) { begin(); p16(apt->id); p16(anc.type); p8(anc.st); p16(anc.par); event(CMD, apt->sink ? 0x8017 : 0x8018, 1); }
static void a_sys(void) { begin(); p16(apr.type); p16(apr.val); event(CMD, 0x8011, 1); }
static void a_avail(void) {                                                   // a fonte e os apelidos dela
  struct pt *r = apt; for (int i = 0; i < 160; i++) if (pts[i].used && pts[i].sink == r->sink && pts[i].real == r->id && pts[i].visible) {
    pts[i].avail = r->avail; pts[i].reason = r->reason; begin(); p16(pts[i].id); p8(r->avail); p16(r->reason); event(CMD, r->sink ? 0x800d : 0x800e, 1); }
}
static void a_new(void) { begin(); if (apt->sink) put_sink(apt); else put_source(apt); event(CMD, apt->sink ? 0x8004 : 0x8006, 1); }
static u16 adom;
static void a_dom(void) { u8 s[11]; u16 c = domclient(adom); le16(s, RC); le16(s + 2, adom); le16(s + 4, 1); s[6] = 1; le16(s + 7, 0xffff); le16(s + 9, 0); to_peer(c, 0x12, s, 11); }

static void command(u16 m, u16 from) {
  struct pt *p; u16 a, b; u32 l;
  switch (m) {
  case 1: a = g16(); b = g16(); p = find(0, a); LOG("connect fonte %u saída %u (cliente %04x)%s\n", a, b, from, p ? "" : ": fonte não registrada"); amc = 0;
    if (p) for (int i = 0; i < 32; i++) { if (!mcs[i].st) { if (!amc) amc = &mcs[i]; continue; } struct pt *o = find(0, mcs[i].src); if (mcs[i].sink == b && o && o->cls == p->cls) { begin(); stop(&mcs[i]); } }   // uma por classe
    begin(); if (!amc) { p16(0); p8(E_NON_EXISTENT); break; }
    memset(amc, 0, sizeof *amc); amc->id = nextmc++; if (!nextmc) nextmc = 1; amc->src = a; amc->sink = b; amc->st = W_CON; amc->t = time(0); p16(amc->id); p8(E_OK); after = a_conn; break;
  case 2: a = g16(); amc = 0; for (int i = 0; i < 32; i++) if (mcs[i].st && mcs[i].id == a) amc = &mcs[i]; LOG("disconnect %u\n", a); p8(amc ? E_OK : E_NON_EXISTENT); if (amc) after = a_disc; break;
  case 3: case 4: p = find(1, g16()); a = g16(); if (p) { p->vol = m == 3 ? (i16)a : p->vol + (i16)a; apt = p; after = a_vol; } p8(p ? E_OK : E_NON_EXISTENT); break;
  case 5: p = find(1, g16()); a = g8(); if (p) { p->mute = a; apt = p; after = a_mute; } p8(p ? E_OK : E_NON_EXISTENT); break;
  case 6: case 7: p = find(m == 6, g16()); apr.type = g16(); apr.val = g16(); if (p) { int i; for (i = 0; i < p->nsp && p->sp[i].type != apr.type; i++) ; if (i < 24) { p->sp[i] = apr; if (i == p->nsp) p->nsp++; } apt = p; after = a_prop; } p8(p ? E_OK : E_NON_EXISTENT); break;
  case 8: { apr.type = g16(); apr.val = g16(); int i; for (i = 0; i < nsys && sysp[i].type != apr.type; i++) ; if (i < 40) { sysp[i] = apr; if (i == nsys) nsys++; } after = a_sys; p8(E_OK); LOG("propriedade do sistema %u = %d\n", apr.type, apr.val); } break;
  case 9: put_mcs(); p8(E_OK); break;
  case 22: put_mcs(); break;
  case 10: case 11: l = lbeg(); for (int i = 0; i < 160; i++) if (pts[i].used && pts[i].visible && pts[i].sink == (m == 10)) { if (m == 10) put_sink(&pts[i]); else put_source(&pts[i]); } lend(l); p8(E_OK); break;
  case 12: case 13: props(find(m == 12, g16())); break;
  case 18: case 19: nots(find(m == 18, g16())); break;
  case 14: l = lbeg(); lend(l); p8(E_OK); break;
  case 15: l = lbeg(); for (int i = 0; i < ncls; i++) { p16(cls[i].id); pstr(cls[i].name); u32 x = lbeg(); lend(x); } lend(l); p8(E_OK); break;
  case 16: l = lbeg(); for (int i = 0; i < nsys; i++) { p16(sysp[i].type); p16(sysp[i].val); } lend(l); p8(E_OK); break;
  case 17: p16(0); p8(E_OK); break;
  case 20: case 21: p = find(m == 20, g16()); anc.type = g16(); anc.st = g8(); anc.par = g16(); if (p) { apt = p; after = a_not; } p8(p ? E_OK : E_NON_EXISTENT); break;
  case 23: case 24: g16(); p = find(1, g16()); p8(p ? E_OK : E_NON_EXISTENT); break;
  case 25: p = find(1, g16()); p16(p ? p->vol : 0); p8(p ? E_OK : E_NON_EXISTENT); break;
  default: LOG("CommandControl método %u desconhecido\n", m); p8(E_NON_EXISTENT);
  }
}
static void observer(u16 m, u16 from) {
  char nm[56]; struct pt *p; u16 a; int i;
  switch (m) {
  case 1: a = g16(); gstr(nm, 40); for (i = 0; i < ndom && dom[i].id != a; i++) ; if (i == 12) { p16(0); p8(E_NON_EXISTENT); break; } if (i == ndom) ndom++;
    dom[i].id = a; dom[i].client = from; memcpy(dom[i].name, nm, 40); LOG("domínio %u '%s' (cliente %04x)\n", a, nm, from); p16(a); p8(E_OK); adom = a; after = a_dom; break;
  case 4: { a = g16(); gstr(nm, sizeof nm); LOG("gateway %u '%s'\n", a, nm); p16(a); p8(E_OK); } break;
  case 17: case 30: a = g16(); gstr(nm, sizeof nm); LOG("conversor %u '%s'\n", a, nm); p16(a); p8(E_OK); break;
  case 7: case 12: p = reg(m == 7); p16(p ? p->id : 0); p8(p ? E_OK : E_NON_EXISTENT); if (p) { apt = p; if (p->visible) after = a_new; } break;
  case 8: case 13: p = find(m == 8, g16()); if (p) { a = p->id; p->used = 0; } p8(p ? E_OK : E_NON_EXISTENT); break;
  case 3: gstr(nm, 40); for (i = 0; i < ndom && strcmp(dom[i].name, nm); i++) ; p16(i < ndom ? dom[i].id : 0); p8(i < ndom ? E_OK : E_NON_EXISTENT); break;
  case 9: case 14: gstr(nm, sizeof nm); p = findname(m == 9, nm); LOG("peek '%s'\n", nm); p16(p ? p->id : 0); p8(p ? E_OK : E_NON_EXISTENT); break;
  case 10: case 15: gstr(nm, 40); for (i = 0; i < ncls && strcmp(cls[i].name, nm); i++) ; LOG("peekClass(%s) '%s'\n", m == 10 ? "saída" : "fonte", nm); p16(i < ncls ? cls[i].id : 0); p8(i < ncls ? E_OK : E_NON_EXISTENT); break;
  case 21: case 22: p = find(m == 21, g16()); if (p) { p->avail = g8(); p->reason = g16(); LOG("%s %u disponibilidade %u motivo %u\n", m == 21 ? "saída" : "fonte", p->id, p->avail, p->reason); apt = p; after = a_avail; } break;
  case 25: case 26: p = find(m == 25, g16()); if (p) { a = g16(); u16 v = g16(); begin(); p16(p->id); p16(a); p16(v); event(CMD, m == 25 ? 0x8015 : 0x8016, m == 25 ? 2 : 3); begin(); } break;
  case 20: LOG("domínio %u completo\n", g16()); break;
  case 19: case 23: case 24: case 27: case 28: break;
  case 29: p8(1); break;                                                     // RR_READY
  default: p8(E_OK);
  }
}
static void dump(const char *w, const u8 *p, u32 n) { LOG("%s", w); for (u32 i = 0; i < n && i < 220; i++) fprintf(stderr, "%02x", p[i]); fprintf(stderr, "\n"); }
static int trace;
static void handle_cmd(u8 cmd, u16 client, const u8 *pl, u32 n) {
  if (cmd == 0x07) { frame(rm, 0x08, me, 0, 0); return; }
  if (cmd == 0x12 && n >= 11) {                                               // SUBSCRIBE: [svc][inst][grupo][major][evento][pendente]
    u16 svc = rl16(pl), grp = rl16(pl + 4), ev = rl16(pl + 7); u8 k[12]; int i; memcpy(k, pl, 4); le16(k + 4, grp); le16(k + 6, client); le16(k + 8, ev); memcpy(k + 10, pl + 9, 2); to_peer(client, 0x17, k, 12);
    for (i = 0; i < nsub && !(sub[i].svc == svc && sub[i].grp == grp && sub[i].client == client); i++) ; if (i == nsub && nsub < 256) { sub[nsub].svc = svc; sub[nsub].grp = grp; sub[nsub++].client = client; }
    if (i < nsub - 1 && ev != 0x8001 && ev != 0xffff) return;                 // já assinava: o valor inicial só interessa aos campos
    if (grp == 1 && (ev == 0xffff || ev == 0x8001)) { begin(); if (svc == OBS) p8(1); else put_mcs(); emit(client, svc, 1, 0x8001, 0, sess++, 0x02); }
    LOG("cliente %04x assina %04x grupo %u\n", client, svc, grp); return;
  }
  if (cmd == 0x13 && n >= 6) { for (int i = 0; i < nsub; i++) if (sub[i].svc == rl16(pl) && sub[i].grp == rl16(pl + 4) && sub[i].client == client) sub[i--] = sub[--nsub]; return; }
  if (cmd != 0x18 || n < 22) return;
  const u8 *m = pl + 6; u16 svc = m[0] << 8 | m[1], meth = m[2] << 8 | m[3], cl = m[8] << 8 | m[9], ss = m[10] << 8 | m[11], from = rl16(pl + 4); u8 type = m[14];
  ip = m + 16; ie = pl + n; bad = 0; after = 0; if (trace) { char w[64]; snprintf(w, sizeof w, "%04x.%u tipo %02x de %04x: ", svc, meth, type, from); dump(w, ip, ie - ip); }
  if (svc == RC) { if (type == 0x02) ack(meth); return; }
  if (type > 1 || (svc != CMD && svc != OBS)) return;
  begin(); if (svc == CMD) command(meth, from); else observer(meth, from);
  if (type == 0) emit(from, svc, 1, meth, cl, ss, 0x80);
  if (after) after();
}

// ---- conexões de entrada e registro no vsomeipd
struct conn { int fd, len, gotid; u8 b[32768]; }; static struct conn cn[NCONN];
static void offer_event(u16 svc, u16 ev, u8 kind, u8 rel, u16 grp) { u8 y[14]; le16(y, svc); le16(y + 2, 1); le16(y + 4, ev); y[6] = kind; y[7] = 1; y[8] = rel; y[9] = 0; le16(y + 10, 1); le16(y + 12, grp); frame(rm, 0x1b, me, y, 14); }
static void do_register(void) {
  registered = 1; frame(rm, 0x06, me, 0, 0);
  u8 o[9] = {CMD & 255, CMD >> 8, 1, 0, 1, 1, 0, 0, 0}; frame(rm, 0x10, me, o, 9); o[0] = OBS & 255; o[5] = 0; frame(rm, 0x10, me, o, 9);
  offer_event(CMD, 0x8001, 2, 2, 1); for (u16 e = 0x8002; e <= 0x8018; e++) offer_event(CMD, e, 0, 2, e == 0x8015 ? 2 : e == 0x8016 ? 3 : 1); offer_event(OBS, 0x8001, 2, 1, 1); LOG("serviços oferecidos\n");
}
static void feed(struct conn *c) {
  ssize_t r = read(c->fd, c->b + c->len, sizeof c->b - c->len); if (r <= 0) { close(c->fd); c->fd = -1; return; } c->len += r;
  int off = 0; if (!c->gotid) { if (c->len < 3 || c->len < 3 + c->b[2]) return; c->gotid = 1; off = 3 + c->b[2]; }
  while (c->len - off >= 4 + HL) {
    u8 *f = c->b + off; if (!(f[0] == 0x67 && f[1] == 0x37 && f[2] == 0x6d && f[3] == 0x07)) { off++; continue; }
    u32 sz; memcpy(&sz, f + HL, 4); if (sz > sizeof c->b - 17) { off++; continue; } if (c->len - off < (int)(17 + sz)) break;
    if (f[4] == 0x05 && !registered) do_register(); handle_cmd(f[4], rl16(f + 7), f + 13, sz); off += 17 + sz;
  }
  if (off) { memmove(c->b, c->b + off, c->len - off); c->len -= off; }
}

static int tok(char **p, char **out) { while (**p == ' ') (*p)++; if (!**p) return 0; *out = *p; while (**p && **p != ' ') (*p)++; if (**p) { **p = 0; (*p)++; } return 1; }
static void load_table(const char *path) {
  static char buf[16384]; int fd = open(path, 0), n; if (fd < 0) return; n = read(fd, buf, sizeof buf - 1); close(fd); buf[n > 0 ? n : 0] = 0;
  for (char *l = buf; *l;) {
    char *e = l; while (*e && *e != '\n') e++; if (*e) *e++ = 0; char *p = l, *t[6] = {"", "", "", "", "", ""}; int k = 0; while (k < 6 && tok(&p, &t[k])) k++;
    if (k >= 6 && (t[0][0] == 'S' || t[0][0] == 'D')) {                   // S <id> <domínio> <classe> <formatos> <nome>; D <id> <domínio> <formatos> <propriedade de estado> <nome>
      int src = t[0][0] == 'S'; struct pt *s = mk(!src, strtol(t[1], 0, 0)); char *f = t[src ? 4 : 3]; if (!s) return; s->dom = strtol(t[2], 0, 0); s->cls = src ? strtol(t[3], 0, 0) : 0; s->visible = src; s->avail = 2; s->mute = 2;
      while (*f >= '0' && *f <= '9' && s->nfmt < 10) { s->fmt[s->nfmt++] = strtol(f, &f, 10); if (*f == ',') f++; } if (!src) s->stp = strtol(t[4], 0, 0); snprintf(s->name, sizeof s->name, "%s", t[5]);
    } else if (k >= 4 && t[0][0] == 'A') {                                      // A <id pedido pelo HMI> <id da fonte> <nome>
      struct pt *o = find(0, strtol(t[2], 0, 0)), *s = o ? mk(0, strtol(t[1], 0, 0)) : 0; if (s) { s->real = o->id; s->dom = o->dom; s->cls = o->cls; s->avail = 2; s->mute = 2; s->visible = 1; o->visible = 0; snprintf(s->name, sizeof s->name, "%s", t[3]); }
    } else if (k >= 3 && t[0][0] == 'C' && ncls < 40) { cls[ncls].id = strtol(t[1], 0, 0); snprintf(cls[ncls++].name, 40, "%s", t[2]); }
    else if (k >= 3 && t[0][0] == 'P' && nsys < 40) { sysp[nsys].type = strtol(t[1], 0, 0); sysp[nsys++].val = strtol(t[2], 0, 0); }
    else if (t[0][0] == 'T' && k) trace = 1;
    l = e;
  }
}

int main(int argc, char **argv) {
  load_table(argc > 1 ? argv[1] : "/idemu/audio.tab"); signal(13, (void*)1);
  rm = unix_connect(SOCKDIR "vsomeip-0"); if (rm < 0) { LOG("sem vsomeipd\n"); return 1; }
  hello(rm, 0xffff); frame(rm, 0x00, 0xffff, (const u8*)"idemu-am", 8);
  { u8 t[64]; int got = 0; while (got < 19) { ssize_t r = read(rm, t + got, sizeof t - got); if (r <= 0) return 2; got += r; } me = rl16(t + 13); }
  char path[64]; snprintf(path, sizeof path, SOCKDIR "vsomeip-%x", me); unlink(path);
  lsn = socket(1, 1, 0); struct { u16 f; char p[108]; } a; memset(&a, 0, sizeof a); a.f = 1; memcpy(a.p, path, strlen(path)); if (bind(lsn, &a, sizeof a) || listen(lsn, NCONN)) return 3; chmod(path, 0666);
  LOG("cliente %04x\n", me); { u8 port[2] = {0, 0}; frame(rm, 0x02, me, port, 2); }
  for (int i = 0; i < NCONN; i++) cn[i].fd = -1;
  for (;;) {
    struct pf p[NCONN + 2]; int n = 0, map[NCONN + 2]; p[n].fd = lsn; map[n++] = -1; p[n].fd = rm; map[n++] = -2;
    for (int i = 0; i < NCONN; i++) if (cn[i].fd >= 0) { p[n].fd = cn[i].fd; map[n++] = i; }
    for (int i = 0; i < n; i++) { p[i].ev = 1; p[i].rev = 0; }
    poll(p, n, 500); tick();
    if (p[0].rev & 1) { int f = accept(lsn, 0, 0), i; for (i = 0; i < NCONN && cn[i].fd >= 0; i++) ; if (i == NCONN) close(f); else { cn[i].fd = f; cn[i].len = 0; cn[i].gotid = 0; } }
    if (p[1].rev & 0x19) { u8 t[4096]; ssize_t k = read(rm, t, sizeof t); if (k <= 0) { LOG("vsomeipd fechou\n"); return 4; }
      for (ssize_t j = 0; j + 13 <= k; j++) if (t[j] == 0x67 && t[j+1] == 0x37 && t[j+2] == 0x6d && t[j+3] == 0x07) { if (t[j+4] == 0x07) frame(rm, 0x08, me, 0, 0); else if (t[j+4] == 0x05 && !registered) do_register(); } }
    for (int k = 2; k < n; k++) if (p[k].rev & 0x19) feed(&cn[map[k]]);
  }
}
