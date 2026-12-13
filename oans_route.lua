-- ── Dispatcher addition: X-Plane ATC's taxi route on the OANS ─────────
-- Dispatcher writes acd_route.txt next to this file: one "lat lon" line per waypoint of
-- the route X-Plane ATC gave (Log_ATC.txt), then "END <runway or stand>". An empty or
-- missing file draws nothing. Kept in one global table (adds no top-level locals) and
-- always called through pcall, so a fault here can never stop the map.
ACD_ROUTE = { calls = 0, pts = nil, finish = nil }
function ACD_ROUTE.read()
    ACD_ROUTE.calls = ACD_ROUTE.calls + 1
    if ACD_ROUTE.calls % 30 ~= 1 then return end          -- re-read about every 30 frames
    local f = io.open(SCRIPTS .. "acd_route.txt", "rb")
    if not f then ACD_ROUTE.pts, ACD_ROUTE.finish = nil, nil; return end
    local txt = f:read("a") or ""
    f:close()
    local pts, finish = {}, nil
    for line in txt:gmatch("[^\r\n]+") do
        local la, lo = line:match("^%s*(%-?%d+%.?%d*)%s+(%-?%d+%.?%d*)%s*$")
        if la then
            pts[#pts + 1] = {tonumber(la), tonumber(lo)}
        else
            local e = line:match("^END%s+(.-)%s*$")
            if e and e ~= "" then finish = e:sub(1, 8) end
        end
    end
    ACD_ROUTE.pts = (#pts >= 2) and pts or nil
    ACD_ROUTE.finish = finish
end
function ACD_ROUTE.draw(C, G, lat, lon, position_valid)
    ACD_ROUTE.read()
    local P = ACD_ROUTE.pts
    if not P or not G or not G.W or not C or not C.XY then return end
    local W = {}
    for i = 1, #P do local x, y = G.W(P[i][1], P[i][2]); W[i] = {x, y} end
    -- start at the aircraft's foot point on the nearest leg: the part behind is not drawn
    local s, fx, fy = 1, W[1][1], W[1][2]
    if position_valid then
        local ox, oy = G.W(lat, lon)
        local best = math.huge
        for i = 1, #W - 1 do
            local ax, ay, bx, by = W[i][1], W[i][2], W[i+1][1], W[i+1][2]
            local dx, dy = bx - ax, by - ay
            local L = dx * dx + dy * dy
            local t = 0
            if L > 0 then t = math.max(0, math.min(1, ((ox - ax) * dx + (oy - ay) * dy) / L)) end
            local qx, qy = ax + t * dx, ay + t * dy
            local d = (qx - ox) * (qx - ox) + (qy - oy) * (qy - oy)
            if d < best then best, s, fx, fy = d, i, qx, qy end
        end
    end
    local sx = {}
    sx[1] = {C.XY(fx, fy)}
    for i = s + 1, #W do sx[#sx + 1] = {C.XY(W[i][1], W[i][2])} end
    for pass = 1, 2 do
        local col, th = (pass == 1) and MC.bg or MC.mag, (pass == 1) and 3.4 or 2.0
        for i = 1, #sx - 1 do DL.line(sx[i][1], sx[i][2], sx[i+1][1], sx[i+1][2], col, th) end
    end
    local ex, ey = sx[#sx][1], sx[#sx][2]
    DL.circlef(ex, ey, 3.2, MC.bg, 12)
    DL.circlef(ex, ey, 2.2, MC.mag, 12)
    if ACD_ROUTE.finish then DL.text(ex + 5, ey - 4, MC.mag, ACD_ROUTE.finish, 9) end
end

-- CALL (inserted in a350_render, before the ownship is drawn):
    pcall(ACD_ROUTE.draw, C, G, lat, lon, position_valid) -- Dispatcher: ATC taxi route under the ownship
