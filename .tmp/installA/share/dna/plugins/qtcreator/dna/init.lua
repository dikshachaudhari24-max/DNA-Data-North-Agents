local Action = require("Action")
local Utils = require("Utils")

local function extensionDirectory()
    local source = debug.getinfo(1, "S").source:sub(2)
    return Utils.FilePath.fromUserInput(source):parentDir()
end

local function setup()
    local icon = extensionDirectory():resolvePath("dna-logo.svg")
    Action.create("DNA.OpenDashboard", {
        text = "Open DNA Dashboard",
        icon = icon,
        iconText = "DNA",
        toolTip = "Open DNA for the current Qt Creator project",
        commandDescription = "Open the local DNA dashboard with Qt Creator's active project selected.",
        defaultKeySequence = "Ctrl+Alt+D",
        containers = { "QtCreator.Menu.Tools" },
        onTrigger = function()
            Action.trigger("Tools.External.DNA.OpenDashboard")
        end,
    })
end

return { setup = setup }
