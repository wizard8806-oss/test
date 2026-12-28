-- Offline model for the first-event reader. No startup handler, device or file I/O.
-- "read" is the simulator's substitute for ReadHoldingRegistersAsUInt16.
-- One explicit observation per call. Only cache identifiers while observations stay valid.
local slots = {3240, 3320, 3400, 3480}
local function progressed(now, old)
    local d = (now - old) % 65536
    return d > 0 and d < 32768
end

return function(read)
    local function words(base, count)
        local err, data = read(base, count, false, "10325476")
        if err ~= false or type(data) ~= "table" or #data ~= count then error("read") end
        for i = 1, count do
            local v = data[i]
            if type(v) ~= "number" or v < 0 or v > 65535 or v % 1 ~= 0 then error("word") end
        end
        return data
    end

    local function markers()
        if words(2554, 1)[1] ~= 32 or words(2329, 1)[1] ~= 27110 then error("map") end
        local plc = words(2840, 1)[1]
        local sig = words(3200, 2)
        if sig[1] ~= 27426 or sig[2] ~= 38109 then error("signature") end
        return plc, words(3203, 1)[1]
    end

    local function ids()
        local numbers = {}
        for _, base in ipairs(slots) do numbers[base] = words(base, 1)[1] end
        return numbers
    end

    local cache, previous, first
    local function observe()
        local plc, scan = markers()
        local numbers = ids()
        if not previous then
            first, previous = numbers, {plc, scan}
            return "baseline"
        end
        if not progressed(plc, previous[1]) or not progressed(scan, previous[2]) then
            error("stale")
        end
        local changed = {}
        for _, base in ipairs(slots) do
            local seq = numbers[base]
            if seq ~= 0 and (not cache or cache[base] ~= seq) then
                local data = {}
                for _, offset in ipairs({0, 28, 56}) do
                    local block = words(base + offset, math.min(28, 76 - offset))
                    for _, x in ipairs(block) do data[#data + 1] = x end
                end
                if data[1] ~= seq or words(base, 1)[1] ~= seq then error("sequence") end
                changed[base] = {words = data, occupied_at_start = first[base] == seq}
            end
        end
        if next(changed) then
            local end_plc, end_scan = markers()
            if (plc ~= end_plc and not progressed(end_plc, plc)) or
               (scan ~= end_scan and not progressed(end_scan, scan)) then error("reset") end
            local final = ids()
            for _, base in ipairs(slots) do
                if final[base] ~= numbers[base] then error("unstable") end
            end
        end
        previous, cache = {plc, scan}, numbers
        return "verified", changed, numbers
    end
    return function()
        local ok, state, data, numbers = pcall(observe)
        if not ok then
            -- A recorder could have been reset while its identity was unknown.
            cache, previous, first = nil, nil, nil
            return "unknown"
        end
        if state == "baseline" then return state end
        return state, data, numbers
    end
end
