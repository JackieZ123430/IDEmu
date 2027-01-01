// idemusysd: systemd falso (org.freedesktop.systemd1 no barramento de sistema) para o mediaonoff do iDrive 8.
// O mediaonoff chama Manager.Subscribe e StartUnit/StopUnit e espera o sinal JobRemoved; sem o serviço o QDBusInterface nem é criado.
// Aqui: Subscribe/Unsubscribe vazios, cada job (Start/Stop/Restart/...) devolve um caminho de job e emite JobRemoved(id, job, unit, "done").
// Escrito do zero a partir da API D-Bus pública do systemd; nada derivado do firmware.
typedef unsigned long ul; typedef unsigned u32;
extern int printf(const char *, ...); extern int fflush(void *); extern void *stdout; extern int strcmp(const char *, const char *); extern int usleep(unsigned);
extern int snprintf(char *, ul, const char *, ...);
#define LOG(...) do { printf("[idemusysd] " __VA_ARGS__); fflush(stdout); } while (0)
typedef struct DBusConnection DBusConnection; typedef struct DBusMessage DBusMessage;
typedef struct { void *a[16]; } It;
typedef struct { const char *name, *message; unsigned flags; void *pad; char more[32]; } Err;
extern int dbus_threads_init_default(void); extern void dbus_error_init(Err *);
extern DBusConnection *dbus_bus_get(int, Err *); extern int dbus_bus_request_name(DBusConnection *, const char *, unsigned, Err *);
extern int dbus_connection_add_filter(DBusConnection *, int (*)(DBusConnection *, DBusMessage *, void *), void *, void *);
extern int dbus_connection_read_write_dispatch(DBusConnection *, int); extern int dbus_connection_send(DBusConnection *, DBusMessage *, u32 *);
extern void dbus_connection_set_exit_on_disconnect(DBusConnection *, int);
extern DBusMessage *dbus_message_new_method_return(DBusMessage *); extern DBusMessage *dbus_message_new_error(DBusMessage *, const char *, const char *);
extern DBusMessage *dbus_message_new_signal(const char *, const char *, const char *); extern void dbus_message_unref(DBusMessage *);
extern const char *dbus_message_get_path(DBusMessage *); extern const char *dbus_message_get_member(DBusMessage *); extern const char *dbus_message_get_interface(DBusMessage *);
extern int dbus_message_get_type(DBusMessage *);
extern int dbus_message_iter_init(DBusMessage *, It *); extern void dbus_message_iter_init_append(DBusMessage *, It *); extern void dbus_message_iter_get_basic(It *, void *);
extern int dbus_message_iter_next(It *); extern int dbus_message_iter_append_basic(It *, int, const void *);
extern int dbus_message_iter_open_container(It *, int, const char *, It *); extern int dbus_message_iter_close_container(It *, It *);
#define SYSD "org.freedesktop.systemd1"
#define MGR SYSD ".Manager"
#define OBJ "/org/freedesktop/systemd1"
static const char *XML =
 "<!DOCTYPE node PUBLIC \"-//freedesktop//DTD D-BUS Object Introspection 1.0//EN\" \"http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd\">"
 "<node><interface name=\"org.freedesktop.DBus.Introspectable\"><method name=\"Introspect\"><arg type=\"s\" direction=\"out\"/></method></interface>"
 "<interface name=\"org.freedesktop.DBus.Properties\"><method name=\"Get\"><arg type=\"s\" direction=\"in\"/><arg type=\"s\" direction=\"in\"/><arg type=\"v\" direction=\"out\"/></method>"
 "<method name=\"GetAll\"><arg type=\"s\" direction=\"in\"/><arg type=\"a{sv}\" direction=\"out\"/></method></interface>"
 "<interface name=\"" MGR "\">"
 "<method name=\"Subscribe\"/><method name=\"Unsubscribe\"/>"
 "<method name=\"StartUnit\"><arg type=\"s\" direction=\"in\"/><arg type=\"s\" direction=\"in\"/><arg type=\"o\" direction=\"out\"/></method>"
 "<method name=\"StopUnit\"><arg type=\"s\" direction=\"in\"/><arg type=\"s\" direction=\"in\"/><arg type=\"o\" direction=\"out\"/></method>"
 "<method name=\"RestartUnit\"><arg type=\"s\" direction=\"in\"/><arg type=\"s\" direction=\"in\"/><arg type=\"o\" direction=\"out\"/></method>"
 "<method name=\"TryRestartUnit\"><arg type=\"s\" direction=\"in\"/><arg type=\"s\" direction=\"in\"/><arg type=\"o\" direction=\"out\"/></method>"
 "<method name=\"ReloadUnit\"><arg type=\"s\" direction=\"in\"/><arg type=\"s\" direction=\"in\"/><arg type=\"o\" direction=\"out\"/></method>"
 "<method name=\"GetUnit\"><arg type=\"s\" direction=\"in\"/><arg type=\"o\" direction=\"out\"/></method>"
 "<method name=\"ListUnits\"><arg type=\"a(ssssssouso)\" direction=\"out\"/></method>"
 "<signal name=\"JobNew\"><arg type=\"u\"/><arg type=\"o\"/><arg type=\"s\"/></signal>"
 "<signal name=\"JobRemoved\"><arg type=\"u\"/><arg type=\"o\"/><arg type=\"s\"/><arg type=\"s\"/></signal>"
 "<signal name=\"UnitNew\"><arg type=\"s\"/><arg type=\"o\"/></signal><signal name=\"UnitRemoved\"><arg type=\"s\"/><arg type=\"o\"/></signal>"
 "</interface></node>";
static u32 jobid = 100;
static int filt(DBusConnection *c, DBusMessage *m, void *u) {
  if (dbus_message_get_type(m) != 1) return 1;
  const char *path = dbus_message_get_path(m), *ifc = dbus_message_get_interface(m), *mem = dbus_message_get_member(m);
  if (!mem) return 1; if (!ifc) ifc = ""; if (!path) path = "";
  LOG("call %s %s.%s\n", path, ifc, mem);
  DBusMessage *r = 0; It a, it;
  if (!strcmp(mem, "Introspect")) { r = dbus_message_new_method_return(m); dbus_message_iter_init_append(r, &it); dbus_message_iter_append_basic(&it, 's', &XML); }
  else if (!strcmp(ifc, "org.freedesktop.DBus.Properties")) {
    if (!strcmp(mem, "GetAll")) { r = dbus_message_new_method_return(m); dbus_message_iter_init_append(r, &it); It d; dbus_message_iter_open_container(&it, 'a', "{sv}", &d); dbus_message_iter_close_container(&it, &d); }
    else r = dbus_message_new_error(m, "org.freedesktop.DBus.Error.UnknownProperty", "no such property");
  } else if (!strcmp(ifc, MGR)) {
    if (!strcmp(mem, "Subscribe") || !strcmp(mem, "Unsubscribe")) r = dbus_message_new_method_return(m);
    else if (!strcmp(mem, "GetUnit")) { r = dbus_message_new_method_return(m); dbus_message_iter_init_append(r, &it); const char *p = OBJ "/unit/idemu"; dbus_message_iter_append_basic(&it, 'o', &p); }
    else if (!strcmp(mem, "ListUnits")) { r = dbus_message_new_method_return(m); dbus_message_iter_init_append(r, &it); It d; dbus_message_iter_open_container(&it, 'a', "(ssssssouso)", &d); dbus_message_iter_close_container(&it, &d); }
    else if (!strcmp(mem, "StartUnit") || !strcmp(mem, "StopUnit") || !strcmp(mem, "RestartUnit") || !strcmp(mem, "TryRestartUnit") || !strcmp(mem, "ReloadUnit")) {
      const char *unit = ""; if (dbus_message_iter_init(m, &a)) dbus_message_iter_get_basic(&a, &unit);
      char jp[64]; u32 id = ++jobid; snprintf(jp, sizeof jp, OBJ "/job/%u", id); const char *jps = jp;
      r = dbus_message_new_method_return(m); dbus_message_iter_init_append(r, &it); dbus_message_iter_append_basic(&it, 'o', &jps);
      dbus_connection_send(c, r, 0); dbus_message_unref(r); r = 0;
      DBusMessage *s = dbus_message_new_signal(OBJ, MGR, "JobRemoved"); const char *res = "done"; It si;
      dbus_message_iter_init_append(s, &si); dbus_message_iter_append_basic(&si, 'u', &id); dbus_message_iter_append_basic(&si, 'o', &jps);
      dbus_message_iter_append_basic(&si, 's', &unit); dbus_message_iter_append_basic(&si, 's', &res); dbus_connection_send(c, s, 0); dbus_message_unref(s);
      LOG("%s %s -> job %u done\n", mem, unit, id);
    } else r = dbus_message_new_error(m, "org.freedesktop.DBus.Error.UnknownMethod", "not implemented");
  } else return 1;
  if (r) { dbus_connection_send(c, r, 0); dbus_message_unref(r); }
  return 0;
}
int main(void) {
  Err e; dbus_threads_init_default(); dbus_error_init(&e); DBusConnection *conn = 0;
  for (int i = 0; i < 100 && !conn; i++) { conn = dbus_bus_get(1, &e); if (!conn) { LOG("sem barramento de sistema, tentando de novo\n"); usleep(500000); } }
  if (!conn) return 1;
  dbus_connection_set_exit_on_disconnect(conn, 0);
  int rq = dbus_bus_request_name(conn, SYSD, 4, &e);
  if (rq != 1) { LOG("nao consegui o nome %s (%d)\n", SYSD, rq); return 1; }
  dbus_connection_add_filter(conn, filt, 0, 0);
  LOG("systemd falso no ar\n");
  for (;;) if (!dbus_connection_read_write_dispatch(conn, 100)) { LOG("barramento caiu\n"); return 2; }
}
