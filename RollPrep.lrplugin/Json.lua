local Json = {}

local function isArray(value)
    local count = 0
    local maxIndex = 0

    for key, _ in pairs(value) do
        if type(key) ~= "number" or key < 1 or key % 1 ~= 0 then
            return false
        end
        count = count + 1
        if key > maxIndex then
            maxIndex = key
        end
    end

    return maxIndex == count
end

local function escapeString(value)
    local replacements = {
        ['"'] = '\\"',
        ["\\"] = "\\\\",
        [string.char(8)] = "\\b",
        [string.char(12)] = "\\f",
        [string.char(10)] = "\\n",
        [string.char(13)] = "\\r",
        [string.char(9)] = "\\t",
    }

    return '"' .. tostring(value):gsub('[%z\1-\31\\"]', function(char)
        return replacements[char] or string.format("\\u%04x", string.byte(char))
    end) .. '"'
end

local function encodeValue(value)
    local valueType = type(value)

    if valueType == "nil" then
        return "null"
    elseif valueType == "boolean" then
        return value and "true" or "false"
    elseif valueType == "number" then
        -- Lua 5.1 can inherit a decimal comma from the host. JSON always
        -- uses a decimal point. Never change Lightroom's global locale.
        return (tostring(value):gsub(",", "."))
    elseif valueType == "string" then
        return escapeString(value)
    elseif valueType == "table" then
        local parts = {}

        if isArray(value) then
            for index = 1, #value do
                parts[#parts + 1] = encodeValue(value[index])
            end
            return "[" .. table.concat(parts, ",") .. "]"
        end

        for key, item in pairs(value) do
            if item ~= nil then
                parts[#parts + 1] = escapeString(key) .. ":" .. encodeValue(item)
            end
        end

        return "{" .. table.concat(parts, ",") .. "}"
    end

    error("Cannot JSON-encode value of type " .. valueType)
end

function Json.encode(value)
    return encodeValue(value)
end

local Parser = {}
Parser.__index = Parser

function Parser:new(text)
    return setmetatable({
        text = text,
        index = 1,
        length = #text,
    }, self)
end

function Parser:peek()
    return self.text:sub(self.index, self.index)
end

function Parser:next()
    local char = self:peek()
    self.index = self.index + 1
    return char
end

function Parser:error(message)
    error(message .. " at JSON byte " .. tostring(self.index), 0)
end

function Parser:skipWhitespace()
    while self.index <= self.length do
        local char = self:peek()
        if char ~= " " and char ~= "\n" and char ~= "\r" and char ~= "\t" then
            return
        end
        self.index = self.index + 1
    end
end

function Parser:expect(expected)
    if self:next() ~= expected then
        self:error("Expected '" .. expected .. "'")
    end
end

function Parser:parseString()
    self:expect('"')
    local parts = {}

    while self.index <= self.length do
        local char = self:next()

        if char == '"' then
            return table.concat(parts)
        elseif char == "\\" then
            local escaped = self:next()
            if escaped == '"' or escaped == "\\" or escaped == "/" then
                parts[#parts + 1] = escaped
            elseif escaped == "b" then
                parts[#parts + 1] = string.char(8)
            elseif escaped == "f" then
                parts[#parts + 1] = string.char(12)
            elseif escaped == "n" then
                parts[#parts + 1] = "\n"
            elseif escaped == "r" then
                parts[#parts + 1] = "\r"
            elseif escaped == "t" then
                parts[#parts + 1] = "\t"
            elseif escaped == "u" then
                local hex = self.text:sub(self.index, self.index + 3)
                self.index = self.index + 4
                local codepoint = tonumber(hex, 16)
                if not codepoint then
                    self:error("Invalid unicode escape")
                end
                if codepoint < 128 then
                    parts[#parts + 1] = string.char(codepoint)
                else
                    parts[#parts + 1] = "?"
                end
            else
                self:error("Invalid string escape")
            end
        else
            parts[#parts + 1] = char
        end
    end

    self:error("Unterminated string")
end

function Parser:parseNumber()
    local start = self.index
    local char = self:peek()

    if char == "-" then
        self.index = self.index + 1
    end

    while self.index <= self.length and self:peek():match("%d") do
        self.index = self.index + 1
    end

    if self:peek() == "." then
        self.index = self.index + 1
        while self.index <= self.length and self:peek():match("%d") do
            self.index = self.index + 1
        end
    end

    char = self:peek()
    if char == "e" or char == "E" then
        self.index = self.index + 1
        char = self:peek()
        if char == "+" or char == "-" then
            self.index = self.index + 1
        end
        while self.index <= self.length and self:peek():match("%d") do
            self.index = self.index + 1
        end
    end

    local raw = self.text:sub(start, self.index - 1)
    local value = tonumber(raw)
    if value == nil and raw:find("%.") then
        value = tonumber((raw:gsub("%.", ",")))
    end
    if value == nil then
        self:error("Invalid number")
    end
    return value
end

function Parser:parseLiteral(raw, value)
    if self.text:sub(self.index, self.index + #raw - 1) ~= raw then
        self:error("Expected " .. raw)
    end
    self.index = self.index + #raw
    return value
end

function Parser:parseArray()
    self:expect("[")
    local result = {}
    self:skipWhitespace()

    if self:peek() == "]" then
        self.index = self.index + 1
        return result
    end

    while true do
        result[#result + 1] = self:parseValue()
        self:skipWhitespace()
        local char = self:next()
        if char == "]" then
            return result
        elseif char ~= "," then
            self:error("Expected ',' or ']'")
        end
    end
end

function Parser:parseObject()
    self:expect("{")
    local result = {}
    self:skipWhitespace()

    if self:peek() == "}" then
        self.index = self.index + 1
        return result
    end

    while true do
        self:skipWhitespace()
        if self:peek() ~= '"' then
            self:error("Expected object key")
        end
        local key = self:parseString()
        self:skipWhitespace()
        self:expect(":")
        result[key] = self:parseValue()
        self:skipWhitespace()
        local char = self:next()
        if char == "}" then
            return result
        elseif char ~= "," then
            self:error("Expected ',' or '}'")
        end
    end
end

function Parser:parseValue()
    self:skipWhitespace()
    local char = self:peek()

    if char == '"' then
        return self:parseString()
    elseif char == "{" then
        return self:parseObject()
    elseif char == "[" then
        return self:parseArray()
    elseif char == "t" then
        return self:parseLiteral("true", true)
    elseif char == "f" then
        return self:parseLiteral("false", false)
    elseif char == "n" then
        return self:parseLiteral("null", nil)
    elseif char == "-" or char:match("%d") then
        return self:parseNumber()
    end

    self:error("Unexpected JSON value")
end

function Json.decode(text)
    local parser = Parser:new(text)
    local value = parser:parseValue()
    parser:skipWhitespace()
    if parser.index <= parser.length then
        parser:error("Unexpected trailing content")
    end
    return value
end

return Json
