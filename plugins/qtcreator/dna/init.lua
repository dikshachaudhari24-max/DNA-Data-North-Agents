local Action = require("Action")
local TextEditor = require("TextEditor")
local Gui = require("Gui")
local Utils = require("Utils")
local icon = Utils.FilePath.fromUserInput("@DNA_ICON@")
local attachments = {}
local pending = false

local function openDashboard()
    Action.trigger("Tools.External.DNA.OpenDashboard")
end

local function attachCurrent()
    local editor = TextEditor.currentEditor()
    local attached = false
    for index = #attachments, 1, -1 do
        local entry = attachments[index]
        if not entry.button:isValid() then
            table.remove(attachments, index)
        elseif entry.editor == editor then
            attached = true
        end
    end
    if not editor or attached then return end
    -- In Creator 21 the icon option can leave an empty toolbar slot.
    -- Use the file-backed option and keep a readable label as a fallback.
    local button = Gui.PushButton {
        iconPath = icon,
        text = "DNA",
        flat = true,
        fixedSize = { 66, 24 },
        toolTip = "DNA - Test active project",
        onClicked = openDashboard,
    }
    editor:insertExtraToolBarWidget(TextEditor.Side.Right, button)
    table.insert(attachments, { editor = editor, button = button })
end

-- Qt Creator 21 can deliver an invalid editor to currentChanged. Never use
-- that argument or capture it in a callback. Resolve the active view afresh.
local function scheduleAttach()
    if pending then return end
    pending = true
    Utils.waitms_cb(0, function()
        pending = false
        local ok, message = pcall(attachCurrent)
        if not ok then print("DNA toolbar unavailable: " .. tostring(message)) end
    end)
end

local function setup()
    Action.create("DNA.OpenDashboard", {
        text = "Open DNA Dashboard",
        icon = icon,
        toolTip = "DNA - Inspect the active project in a new chat",
        defaultKeySequences = { "Ctrl+Alt+D" },
        containers = { "QtCreator.Menu.Tools" },
        onTrigger = openDashboard,
    })
    scheduleAttach()
end

return { setup = setup, scheduleAttach = scheduleAttach }
