return {
    Id = "dnaqtcreator",
    DisplayName = "DNA Qt Testing",
    Name = "DNA Qt Testing",
    Version = "0.2.0",
    CompatVersion = "0.2.0",
    VendorId = "datanorthagents",
    Vendor = "Data North Agents",
    Category = "Development",
    Description = "Open the local DNA testing dashboard for the active Qt Creator project.",
    Dependencies = {
        { Id = "lua", Version = "15.0.0" },
    },
    Type = "Script",
    hooks = {
        editors = {
            text = {
                currentChanged = function(editor)
                    require("init").attach(editor)
                end,
            },
        },
    },
    setup = function()
        require("init").setup()
    end,
} --[[@as QtcPlugin]]
