-- texfork.lua: the LuaTeX --lua init script of texfork.py's warm server.
--
-- The job runs as usual until TeX asks for the main file's \begin{document} line.
-- There the process parks: for each request on its socket it checks that the
-- preamble's inputs are unchanged, forks, and the child goes on from that line with
-- the main file's current text, so a pass skips loading the preamble (classes,
-- packages, fonts, Lua modules), with the whole engine state (Lua included) intact.
--
-- A request is a connection to the server's Unix socket carrying the client's own
-- stdin, stdout and stderr (SCM_RIGHTS): the child writes the preamble's terminal
-- output (captured in the server's stdout file) and then its own to the client's
-- descriptors themselves, so a pass prints what a plain run prints, in order, on any
-- kind of stdout. Every regular file open at the fork point gets its own file
-- description in the child; files being written (log, .fls, \openout files of the
-- preamble) and files the preamble wrote and closed are put back to their content at
-- the fork point.
--
-- The preamble's inputs: what the recorder lists, every path Lua's io and lfs
-- functions touched, and every file lookup (\input, \openin, kpse.find_file,
-- kpse.lookup, require), misses included; a lookup whose result would now differ
-- makes the server stale, as does a changed input or ls-R database.
--
-- env: TEXFORK_CTL control directory; TEXFORK_SOCK socket path (relative to the
-- current directory); TEXFORK_READY descriptor closed when the socket listens;
-- TEXFORK_MAIN main file name without .tex; TEXFORK_OUTDIR the job's
-- -output-directory (empty: the current directory), where its log and recorder file
-- are; TEXFORK_IDLE seconds without a request before the server exits; TEXFORK_OWNER
-- pid whose death ends the server (optional). The server also ends when the control
-- directory disappears. Exit codes: 3 no \begin{document} line, 4 no ffi.
texconfig.kpse_init = true
local ffi = ffi or (package.loaded and package.loaded.ffi)
if not ffi then
  io.stderr:write("texfork: no ffi in this LuaTeX\n")
  os.exit(4)
end
local rawopen = io.open    -- LuaTeX wraps io.open later (recorder, openout checks)
local C = ffi.C
local ffi_new, ffi_string, ffi_cast, ffi_copy, ffi_sizeof = ffi.new, ffi.string, ffi.cast, ffi.copy, ffi.sizeof    -- LuaTeX empties the ffi table later
ffi.cdef [[
struct texfork_pollfd { int fd; short events; short revents; };
struct texfork_sockaddr { unsigned short family; char path[108]; };
struct texfork_iovec { void *base; unsigned long len; };
struct texfork_msghdr { void *name; unsigned int namelen; struct texfork_iovec *iov; unsigned long iovlen;
                        void *control; unsigned long controllen; int flags; };
int fork(void);
int waitpid(int pid, int *status, int options);
int open(const char *path, int flags, int mode);
int dup2(int a, int b);
int close(int fd);
int fflush(void *f);
long lseek(int fd, long off, int whence);
long write(int fd, const void *buf, unsigned long n);
long read(int fd, void *buf, unsigned long n);
long readlink(const char *path, char *buf, unsigned long n);
int fcntl(int fd, int cmd, ...);
int getpid(void);
int kill(int pid, int sig);
int poll(struct texfork_pollfd *fds, unsigned long n, int timeout);
int socket(int domain, int type, int protocol);
int bind(int fd, const void *addr, unsigned int len);
int listen(int fd, int backlog);
int accept(int fd, void *addr, void *len);
long recvmsg(int fd, struct texfork_msghdr *msg, int flags);
long send(int fd, const void *buf, unsigned long n, int flags);
int unlink(const char *path);
]]
local O_RDONLY, O_WRONLY, O_CREAT, O_TRUNC = 0, 1, 64, 512
local AF_UNIX, SOCK_STREAM, SOCK_CLOEXEC, MSG_NOSIGNAL, MSG_CMSG_CLOEXEC = 1, 1, 0x80000, 0x4000, 0x40000000
local SOL_SOCKET, SCM_RIGHTS, F_SETFD, FD_CLOEXEC = 1, 1, 2, 1

local ctl = os.getenv("TEXFORK_CTL")
local sockpath = os.getenv("TEXFORK_SOCK")
local ready = tonumber(os.getenv("TEXFORK_READY") or "")
local mainname = os.getenv("TEXFORK_MAIN")
local outdir = os.getenv("TEXFORK_OUTDIR") or ""
local function output(name)   -- a file of the job, where the engine writes it
  return outdir == "" and name or (outdir:gsub("/$", "") .. "/" .. name)
end
local idle = tonumber(os.getenv("TEXFORK_IDLE") or "900")
local owner = tonumber(os.getenv("TEXFORK_OWNER") or "")
local register = callback.register    -- ltluatex hides it later
local findcallback = callback.find
local cwd = lfs.currentdir()
local t0 = os.gettimeofday()
local rawattributes = lfs.attributes
local rawkpse_find, rawkpse_lookup = kpse.find_file, kpse.lookup
local mainpath

-- the readiness descriptor is the client's only: no program the preamble runs inherits it
if ready then C.fcntl(ready, F_SETFD, ffi_cast("int", FD_CLOEXEC)) end

local function log(...)
  local f = rawopen(ctl .. "/server.log", "a")
  if f then
    f:write(string.format("[%d %.3f] ", C.getpid(), os.gettimeofday() - t0), string.format(...), "\n")
    f:close()
  end
end

local function slurp(path)
  local f = rawopen(path, "rb")
  if not f then return nil end
  local d = f:read("a")
  f:close()
  return d
end

local function splitlines(data)
  local lines = {}
  for l in (data .. (data:sub(-1) == "\n" and "" or "\n")):gmatch("(.-)\r?\n") do lines[#lines + 1] = l end
  return lines
end

local function begin_line(lines)
  for i, l in ipairs(lines) do
    if l:match("^[^%%]*\\begin%s*{document}") then return i end
  end
end

local function abspath(p)
  return p:sub(1, 1) == "/" and p or (cwd .. "/" .. p:gsub("^%./", ""))
end

local function inproject(p)
  return abspath(p):sub(1, #cwd + 1) == cwd .. "/"
end

local function shown(p)   -- a path in messages: project files relative to it
  return inproject(p) and abspath(p):sub(#cwd + 2) or p
end

-- what a path holds: missing, a directory, or a file -- project files by content,
-- the rest (the TeX tree, system fonts) by size and mtime
local function pathkey(p)
  local mode = rawattributes(p, "mode")
  if not mode then return "missing" end
  if mode ~= "file" then return mode end
  if inproject(p) then
    local d = slurp(p)
    return d and md5.sumhexa(d) or "unreadable"
  end
  return tostring(rawattributes(p, "size")) .. ":" .. tostring(rawattributes(p, "modification"))
end

-- Until the fork point, every path Lua touches and every file lookup is recorded
-- (the recorder lists only files TeX or io.open opened, and no misses).
local recording = true
local touched, written = {}, {}    -- absolute path -> true
local lookups = {}                 -- key -> {fn, args, result}
local function touch(p, mode)
  if recording and type(p) == "string" then
    local a = abspath(p)
    touched[a] = true
    if type(mode) == "string" and mode:find("[wa+]") then written[a] = true end
  end
end
local function lookup(fn, name, ...)
  local args = table.pack(...)
  local r = fn(...)
  if recording then
    local k = name
    for i = 1, args.n do
      local v = args[i]
      if type(v) == "table" then   -- kpse.lookup's options
        local copy, ks = {}, {}
        for kk, vv in pairs(v) do copy[kk] = vv; ks[#ks + 1] = tostring(kk) .. "=" .. tostring(vv) end
        table.sort(ks)
        args[i], v = copy, "{" .. table.concat(ks, ",") .. "}"
      end
      k = k .. "\0" .. tostring(v)
    end
    if not lookups[k] then lookups[k] = {fn = fn, args = args, result = r} end
  end
  return r
end

-- \input and \openin: TeX's own search (the output directory first, then kpathsea,
-- as LuaTeX does without this callback), recorded
local function find_read(name)
  if outdir ~= "" and name:sub(1, 1) ~= "/" then
    local p = outdir .. "/" .. name
    local f = rawopen(p, "rb")
    if f then f:close() return p end
  end
  return rawkpse_find(name, "tex", true)
end
local function find_read_file(id, name)
  return lookup(find_read, "find_read_file " .. name, name)
end
register("find_read_file", find_read_file)

-- LuaTeX installs its own io functions after this script runs: wrap them when TeX
-- opens its first file
local function wrap_lua()
  local open, lines, input, output_ = io.open, io.lines, io.input, io.output
  io.open = function(p, mode, ...)
    touch(p, mode)
    return open(p, mode, ...)
  end
  io.lines = function(p, ...)
    touch(p)
    return lines(p, ...)
  end
  io.input = function(p, ...)
    if type(p) == "string" then touch(p) end
    return input(p, ...)
  end
  io.output = function(p, ...)
    if type(p) == "string" then touch(p, "w") end
    return output_(p, ...)
  end
  for _, name in ipairs({"attributes", "symlinkattributes", "isfile", "isdir"}) do
    local f = lfs[name]
    if f then lfs[name] = function(p, ...) touch(p) return f(p, ...) end end
  end
  local find, look = kpse.find_file, kpse.lookup
  kpse.find_file = function(...) return lookup(find, "kpse.find_file", ...) end
  if look then kpse.lookup = function(...) return lookup(look, "kpse.lookup", ...) end end
  -- require: where LuaTeX's kpse searcher and package.path would find a module
  local searchers = package.searchers or package.loaders
  if searchers then
    table.insert(searchers, 1, function(mod)
      if recording then
        local file = mod:gsub("%.", "/")
        lookup(rawkpse_find, "require kpse", file, "lua")
        if package.searchpath then lookup(package.searchpath, "require path", mod, package.path) end
      end
      return nil
    end)
  end
end

-- every open regular file; for written ones their bytes so far
local function snapshot_fds()
  C.fflush(nil)
  local snap = {}
  local buf = ffi_new("char[4096]")
  for fd = 3, 1023 do
    local n = C.readlink("/proc/self/fd/" .. fd, buf, 4096)
    if n > 0 then
      local path = ffi_string(buf, n)
      if path:sub(1, 1) == "/" and rawattributes(path, "mode") == "file" then
        local e = {fd = fd, path = path, off = C.lseek(fd, 0, 1)}
        if C.fcntl(fd, 3) % 4 ~= O_RDONLY then e.bytes = slurp(path) or "" end
        snap[#snap + 1] = e
      end
    end
  end
  return snap
end

local function writefile(path, bytes)
  local fd = C.open(path, O_WRONLY + O_CREAT + O_TRUNC, 438)
  if fd < 0 then return nil end
  local done = 0
  while done < #bytes do
    local n = C.write(fd, ffi_cast("const char *", bytes) + done, #bytes - done)
    if n <= 0 then C.close(fd) return nil end
    done = done + n
  end
  return fd
end

local function fail(...)
  log(...)
  os.exit(75)   -- texfork.py: the fork failed, run plain
end

local function restore_fds(snap)
  for _, e in ipairs(snap) do
    local nfd
    if e.bytes then
      nfd = writefile(e.path, e.bytes)
    else
      nfd = C.open(e.path, O_RDONLY, 0)
    end
    if not nfd or nfd < 0 then fail("child: cannot reopen %s", e.path) end
    C.lseek(nfd, e.off, 0)
    C.dup2(nfd, e.fd)
    C.close(nfd)
  end
end

-- files the preamble wrote and closed: back to their content at the fork point
local function restore_closed(closed)
  for path, bytes in pairs(closed) do
    if bytes == false then
      if rawattributes(path, "mode") and not os.remove(path) then fail("child: cannot remove %s", path) end
    elseif slurp(path) ~= bytes then
      local fd = writefile(path, bytes)
      if not fd then fail("child: cannot write %s", path) end
      C.close(fd)
    end
  end
end

local function writeall(fd, bytes)
  local done = 0
  while done < #bytes do
    local n = C.write(fd, ffi_cast("const char *", bytes) + done, #bytes - done)
    if n <= 0 then return end
    done = done + n
  end
end

local function ignored(a)   -- luaotfload's cache: its own index, not the document's input
  return a:find("/luatex%-cache/") ~= nil
end

-- What the preamble read and wrote, from the recorder (-recorder, forced by
-- texfork.py) and the Lua wrappers. A project file the preamble both read and wrote
-- (other than the log and the .fls) cannot be keyed by what it held when read: then
-- the server serves one request only.
local function preamble_state(snap)
  C.fflush(nil)
  local fls = output(tex.jobname .. ".fls")
  local data = slurp(fls) or ""
  local open = {}
  for _, e in ipairs(snap) do open[e.path] = e.bytes and "w" or "r" end
  local ins, outs = {}, {}
  for kind, p in data:gmatch("(%u+) ([^\n]*)") do
    if kind == "INPUT" then ins[abspath(p)] = true elseif kind == "OUTPUT" then outs[abspath(p)] = true end
  end
  for a in pairs(touched) do if not written[a] then ins[a] = true end end
  for a in pairs(written) do outs[a] = true end
  local own = {[abspath(fls)] = true, [abspath(output(tex.jobname .. ".log"))] = true}
  local keys, closed, single = {}, {}, nil
  for a in pairs(ins) do
    if a ~= abspath(mainpath) and not own[a] and not ignored(a) then
      if outs[a] or open[a] == "w" then
        if inproject(a) then single = single or a end
      else
        keys[a] = pathkey(a)
      end
    end
  end
  for a in pairs(outs) do
    if not own[a] and not ignored(a) and open[a] ~= "w" then closed[a] = slurp(a) or false end
  end
  -- kpathsea reads its ls-R databases once: a changed one makes every lookup suspect
  for dir in (kpse.expand_path("$TEXMFDBS") or ""):gmatch("[^:]+") do
    for _, n in ipairs({"ls-R", "ls-r"}) do
      local p = dir .. "/" .. n
      if rawattributes(p, "mode") then keys[p] = pathkey(p) end
    end
  end
  if findcallback("find_read_file") ~= find_read_file then
    single = single or "another find_read_file callback (lookups not recorded)"
  end
  return keys, closed, single
end

local function same(a, b)   -- lookup results: a path, nil, or a list of paths (kpse.lookup all=true)
  if type(a) == "table" and type(b) == "table" then
    if #a ~= #b then return false end
    for i = 1, #a do if a[i] ~= b[i] then return false end end
    return true
  end
  return a == b
end

local function check(keys, plines, n)
  for p, k in pairs(keys) do
    if pathkey(p) ~= k then return false, "input changed: " .. shown(p) end
  end
  for _, l in pairs(lookups) do
    local r = l.fn(table.unpack(l.args, 1, l.args.n))
    if not same(r, l.result) then
      return false, "lookup changed: " .. tostring(l.args[1]) .. " (" .. tostring(l.result) .. " -> " .. tostring(r) .. ")"
    end
  end
  local data = slurp(mainpath)
  if not data then return false, "main file missing" end
  local cur = splitlines(data)
  if begin_line(cur) ~= n then return false, "main file: \\begin{document} moved" end
  for i = 1, n - 1 do
    if cur[i] ~= plines[i] then return false, "main file: preamble line " .. i .. " changed" end
  end
  return true, cur
end

local function exitcode(pid)
  local st = ffi_new("int[1]")
  C.waitpid(pid, st, 0)
  local s = st[0]
  return (s % 128 == 0) and math.floor(s / 256) % 256 or 128 + s % 128
end

local function listen()
  local fd = C.socket(AF_UNIX, SOCK_STREAM + SOCK_CLOEXEC, 0)
  local addr = ffi_new("struct texfork_sockaddr")
  if fd < 0 or #sockpath >= 108 then return nil end
  addr.family = AF_UNIX
  ffi_copy(addr.path, sockpath)
  C.unlink(sockpath)
  if C.bind(fd, addr, ffi_sizeof(addr)) ~= 0 or C.listen(fd, 16) ~= 0 then return nil end
  return fd
end

-- one request: "<fd numbers>\n" with those descriptors of the client attached (a pass),
-- or "check\n" (is the server fresh?) -> targets, fds, line; nil when the client went
-- away before sending it
local function receive(conn)
  local buf = ffi_new("char[256]")
  local cbuf = ffi_new("uint64_t[8]")    -- control buffer, aligned for struct cmsghdr
  local iov = ffi_new("struct texfork_iovec[1]")
  local msg = ffi_new("struct texfork_msghdr")
  local text, fds = "", {}
  while not text:find("\n") do
    iov[0].base, iov[0].len = buf, 256
    msg.iov, msg.iovlen, msg.control, msg.controllen = iov, 1, cbuf, 64
    local n = C.recvmsg(conn, msg, MSG_CMSG_CLOEXEC)
    if n <= 0 then break end
    text = text .. ffi_string(buf, n)
    if msg.controllen >= 16 then
      local len = tonumber(cbuf[0])
      local hdr = ffi_cast("int *", cbuf)
      if hdr[2] == SOL_SOCKET and hdr[3] == SCM_RIGHTS then
        local data = ffi_cast("int *", ffi_cast("char *", cbuf) + 16)
        for i = 0, (len - 16) / 4 - 1 do fds[#fds + 1] = data[i] end
      end
    end
  end
  local line = text:match("^([^\n]*)\n")
  local targets = {}
  for t in (line or ""):gmatch("%d+") do targets[#targets + 1] = tonumber(t) end
  if not line or #targets ~= #fds then
    for _, fd in ipairs(fds) do C.close(fd) end
    return nil
  end
  return targets, fds, line
end

local function reply(conn, text)   -- the client may be gone: never a signal, never a block
  C.send(conn, text, #text, MSG_NOSIGNAL)
end

-- the date and time as plain LuaTeX sets them at its start: from SOURCE_DATE_EPOCH
-- when that is set (local time; LuaTeX does so with or without FORCE_SOURCE_DATE),
-- else from the clock
local function set_time()
  local epoch = tonumber(os.getenv("SOURCE_DATE_EPOCH") or "")
  local now = epoch and os.date("*t", epoch) or os.date("*t")
  tex.set("global", "time", now.hour * 60 + now.min)
  tex.set("global", "day", now.day)
  tex.set("global", "month", now.month)
  tex.set("global", "year", now.year)
end

local function serve(plines, n)
  local snap = snapshot_fds()
  local keys, closed, single = preamble_state(snap)
  recording = false
  -- the files the preamble wrote, open or closed (texfork.py puts them back as they were)
  local list = rawopen(ctl .. "/written", "w")
  if list then
    for _, e in ipairs(snap) do if e.bytes then list:write(e.path, "\n") end end
    for p in pairs(closed) do list:write(p, "\n") end
    list:close()
  end
  local terminal = slurp(ctl .. "/server.out") or ""   -- the preamble's terminal output (stdout, flushed)
  local nk, nl, nc = 0, 0, 0
  for _ in pairs(keys) do nk = nk + 1 end
  for _ in pairs(lookups) do nl = nl + 1 end
  for _ in pairs(closed) do nc = nc + 1 end
  log("fork point: main file line %d, %d preamble inputs, %d lookups, %d written files, %d open files%s",
      n, nk, nl, nc, #snap, single and (", single use (" .. single .. ")") or "")
  local sock = listen()
  if not sock then log("cannot listen on %s", tostring(sockpath)); os.exit(71) end
  if ready then C.close(ready) end   -- the client: the server listens
  local pfd = ffi_new("struct texfork_pollfd[1]")
  local last = os.gettimeofday()
  local served = 0
  while true do
    pfd[0].fd, pfd[0].events, pfd[0].revents = sock, 1, 0
    local conn = C.poll(pfd, 1, 1000) > 0 and C.accept(sock, nil, nil) or -1
    if conn >= 0 then
      last = os.gettimeofday()
      local targets, fds, line = receive(conn)
      local ok, cur
      if targets then
        ok, cur = check(keys, plines, n)
        if single and served > 0 then ok, cur = false, "single use: " .. single end
        if not ok then
          log("stale (%s); exiting", cur)
          reply(conn, "stale " .. cur .. "\n")
          C.unlink(sockpath)
          os.exit(0)
        end
      end
      if line == "check" then   -- fresh: told so, nothing forked
        reply(conn, "ok\n")
      elseif targets then
        C.fflush(nil)
        local pid = C.fork()
        if pid == 0 then
          C.close(sock)
          C.close(conn)
          restore_fds(snap)
          restore_closed(closed)
          for i, fd in ipairs(fds) do C.dup2(fd, targets[i]) end
          for i, fd in ipairs(fds) do if fd ~= targets[i] then C.close(fd) end end
          writeall(1, terminal)
          set_time()
          return cur
        end
        for _, fd in ipairs(fds) do C.close(fd) end
        served = served + 1
        reply(conn, "pid " .. pid .. "\n")
        local code = exitcode(pid)
        log("child %d exit %d", pid, code)
        reply(conn, "exit " .. code .. "\n")
        last = os.gettimeofday()
      end
      C.close(conn)
    else
      local why
      if os.gettimeofday() - last > idle then why = "idle for " .. idle .. " s"
      elseif rawattributes(ctl, "mode") ~= "directory" then why = "control directory gone"
      elseif owner and C.kill(owner, 0) ~= 0 then why = "owner " .. owner .. " gone" end
      if why then log("exiting: %s", why); C.unlink(sockpath); os.exit(0) end
    end
  end
end

-- the main file through a Lua reader, so a child can swap in the current text
local wrapped = false
register("open_read_file", function(name)
  if not wrapped then wrapped = true; wrap_lua() end
  local base = name:match("[^/]*$")
  if base ~= mainname and base ~= mainname .. ".tex" then   -- before the main file: read as TeX would
    local data = slurp(name)
    if not data then return nil end
    if kpse.record_input_file then kpse.record_input_file(name) end
    local ls, j = splitlines(data), 0
    return {reader = function() j = j + 1 return ls[j] end}
  end
  register("open_read_file", nil)
  if kpse.record_input_file then kpse.record_input_file(name) end
  mainpath = name
  local lines = splitlines(slurp(name) or "")
  local n = begin_line(lines)
  if not n then
    log("no \\begin{document} line in %s", name)
    os.exit(3)
  end
  log("main file %s: %d lines, \\begin{document} at line %d", name, #lines, n)
  local i = 0
  return {
    reader = function()
      i = i + 1
      if i == n then lines = serve(lines, n) end
      return lines[i]
    end,
  }
end)
