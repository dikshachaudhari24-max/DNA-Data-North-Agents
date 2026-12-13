local Action = require("Action")
local TextEditor = require("TextEditor")
local Gui = require("Gui")
local Utils = require("Utils")
local icon = Utils.FilePath.fromUserInput("@DNA_ICON@")
local editors = {}

local function openDashboard()
    Action.trigger("Tools.External.DNA.OpenDashboard")
end

local function attach(editor)
    if not editor then return end
    for _, existing in ipairs(editors) do
        if existing == editor then return end
    end
    local button = Gui.ToolButton {
        icon = icon,
        toolTip = "DNA - Test active project",
        onClicked = openDashboard,
    }
    editor:insertExtraToolBarWidget(TextEditor.Side.Right, button)
    table.insert(editors, editor)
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
    attach(TextEditor.currentEditor())
end

return { setup = setup, attach = attach }
