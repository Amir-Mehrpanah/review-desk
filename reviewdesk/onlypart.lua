-- Edited-part builds (onlypart.py): where each top-level body part's material lands, and
-- which .aux lines each part's material wrote.
-- Every node made while part k is read carries attribute onlypartattr = 2k (set at its line
-- in the main file), main-file material after part k carries 2k + 1 (main-file material
-- before the first part 1), so the attribute orders all material; nodes made inside the
-- output routine (headers, footers) carry none. At each shipout: the material whose glyphs
-- or visible rules are on the page. At the end, per part: the page number and PDF page of
-- its first and last page, whether its first page holds no earlier material (fresh) and
-- whether its last page holds later material (any part's or the main file's).
-- Writes: onlypartwattr = k while part k is read (0 elsewhere, none in the output routine).
-- At each shipout every \write to the .aux (the main one or an \include's) on the page is
-- put between two more writes to the same file, \onlypartw{k} before it (k: its
-- onlypartwattr, 0 when none) and \onlypartw{} after it, so the .aux says which part's
-- material wrote each of its non-immediate lines.
-- An alone build (onlypart.write_alone, setup's `alone` > 0): every page before the first that
-- holds part `alone`'s material is discarded, not shipped out (and not counted).
local M = { first = {}, last = {}, shared = {}, phys = 0, alone = 0 }
local attr = luatexbase.registernumber("onlypartattr")
local wattr = luatexbase.registernumber("onlypartwattr")
local GLYPH, RULE, HLIST, VLIST = node.id("glyph"), node.id("rule"), node.id("hlist"), node.id("vlist")
local WHATSIT, WRITE = node.id("whatsit"), node.subtype("write")
local GLUE, KERN, PENALTY, INS, MARK, MATH, DISC = node.id("glue"), node.id("kern"), node.id("penalty"),
  node.id("ins"), node.id("mark"), node.id("math"), node.id("disc")
local streams = {}

function M.setup(mainaux, partaux, alone)
  streams[mainaux] = true
  streams[partaux] = true
  M.alone = alone or 0
end

local function scan(head, found)
  for n in node.traverse(head) do
    local id = n.id
    if id == HLIST or id == VLIST then
      if n.head then scan(n.head, found) end
    elseif id == GLYPH or (id == RULE and n.width ~= 0 and n.height + n.depth ~= 0) then
      local a = node.has_attribute(n, attr)
      if a and a >= 0 then found[a] = true end
    end
  end
end

local function marker(stream, text)
  local w = node.new(WHATSIT, WRITE)
  w.stream = stream
  w.data = text   -- a string: written as it is
  return w
end

local function tag(head)
  local n = head
  while n do
    local id = n.id
    if id == WHATSIT and n.subtype == WRITE and streams[n.stream] then
      local before = marker(n.stream, "\\onlypartw{" .. (node.has_attribute(n, wattr) or 0) .. "}")
      local after = marker(n.stream, "\\onlypartw{}")
      head = node.insert_before(head, n, before)
      head = node.insert_after(head, n, after)
      n = after.next
    else
      if (id == HLIST or id == VLIST) and n.head then n.head = tag(n.head) end
      n = n.next
    end
  end
  return head
end

function M.ship(boxnum)
  local box = tex.box[boxnum]
  local found = {}
  if box and box.head then
    box.head = tag(box.head)
    scan(box.head, found)
  end
  if M.alone > 0 then
    if not found[2 * M.alone] and not M.first[2 * M.alone] then
      tex.sprint("\\DiscardShipoutBox")
      return
    end
  end
  M.phys = M.phys + 1
  local page = tex.count["c@page"]
  local lo, hi = math.huge, -math.huge
  for a in pairs(found) do lo = math.min(lo, a); hi = math.max(hi, a) end
  for a in pairs(found) do
    if not M.first[a] then
      M.first[a] = { page = page, phys = M.phys, fresh = (lo == a) }
    end
    M.last[a] = { page = page, phys = M.phys }
    if a < hi then M.shared[a] = true end
  end
end

-- What the material after a part is put after, where the part ends, as a digest: the
-- items on the current page and on the contribution list (their sizes, glue, kerns and
-- penalties: what the page builder and the interline glue see) and, when the part ends
-- inside a paragraph or a box, that unfinished list in full.
local function fields(n, out, deep)
  for m in node.traverse(n) do
    local id = m.id
    out[#out + 1] = id .. "." .. tostring(m.subtype)
    if id == GLYPH then
      out[#out + 1] = m.char .. "," .. m.font
    elseif id == HLIST or id == VLIST then
      out[#out + 1] = string.format("%d,%d,%d,%d,%d,%d,%.17g", m.width, m.height, m.depth, m.shift,
        m.glue_sign, m.glue_order, m.glue_set)
      if deep and m.head then out[#out + 1] = "("; fields(m.head, out, deep); out[#out + 1] = ")" end
    elseif id == RULE then
      out[#out + 1] = m.width .. "," .. m.height .. "," .. m.depth
    elseif id == GLUE then
      out[#out + 1] = m.width .. "," .. m.stretch .. "," .. m.stretch_order .. "," .. m.shrink .. "," .. m.shrink_order
      if deep and m.leader then out[#out + 1] = "("; fields(m.leader, out, deep); out[#out + 1] = ")" end
    elseif id == KERN then
      out[#out + 1] = tostring(m.kern)
    elseif id == PENALTY then
      out[#out + 1] = tostring(m.penalty)
    elseif id == INS then
      out[#out + 1] = m.height .. "," .. m.depth .. "," .. m.cost
    elseif id == MARK then
      out[#out + 1] = tostring(m.class)
    elseif id == MATH then
      out[#out + 1] = tostring(m.surround)
    elseif id == DISC and deep then
      for _, f in ipairs({ "pre", "post", "replace" }) do
        if m[f] then out[#out + 1] = f .. "("; fields(m[f], out, deep); out[#out + 1] = ")" end
      end
    end
  end
end

function M.tail()
  local out = { tex.pagetotal .. "," .. tex.pagegoal .. "," .. tex.pagedepth }
  if tex.lists.page_head then fields(tex.lists.page_head, out, false) end
  for i = 0, tex.nest.ptr do
    local level = tex.nest[i]
    out[#out + 1] = "|" .. level.mode .. "," .. level.prevdepth .. "," .. level.spacefactor
    if level.head then fields(level.head, out, i > 0) end
  end
  return md5.sumhexa(table.concat(out, ";"))
end

-- Whether TeX holds material where a part starts that a page break would ship out: an
-- unfinished paragraph or box, a page begun (\pagegoal is \maxdimen on an empty page), or a box,
-- rule or insertion waiting to go onto the page. 1 or 0.
local MAXDIMEN = 1073741823
function M.pending()
  if tex.nest.ptr > 0 or tex.pagegoal ~= MAXDIMEN then return 1 end
  for n in node.traverse(tex.lists.contrib_head) do
    local id = n.id
    if id == HLIST or id == VLIST or id == RULE or id == INS then return 1 end
  end
  return 0
end

function M.finish()
  local keys = {}
  for a in pairs(M.first) do if a > 0 and a % 2 == 0 then keys[#keys + 1] = a end end
  table.sort(keys)
  for _, a in ipairs(keys) do
    local f, l = M.first[a], M.last[a]
    tex.sprint(string.format("\\onlypartrecord{%d}{%d}{%d}{%d}{%d}{%d}{%d}",
      a // 2, f.page, f.phys, f.fresh and 1 or 0, l.page, l.phys, M.shared[a] and 1 or 0))
  end
end

return M
