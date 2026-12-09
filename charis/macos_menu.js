// AppKit status item hosted by the system JavaScript for Automation runtime.
ObjC.import('AppKit')
ObjC.import('stdlib')

function run(argv) {
    const core = argv[0] === 'Core'
    const name = 'Charis ' + argv[0]
    const detail = core ? 'Manages local chats and jobs' : 'Connects this Mac to Core for model work'
    const app = $.NSApplication.sharedApplication
    app.setActivationPolicy($.NSApplicationActivationPolicyAccessory)
    const item = $.NSStatusBar.systemStatusBar.statusItemWithLength($.NSVariableStatusItemLength)
    const icon = $.NSImage.imageWithSystemSymbolNameAccessibilityDescription(
        core ? 'cpu' : 'antenna.radiowaves.left.and.right', name)
    item.button.image = icon
    item.button.toolTip = name + ' is running — ' + detail
    const menu = $.NSMenu.alloc.initWithTitle(name)
    menu.autoenablesItems = false
    menu.addItemWithTitleActionKeyEquivalent(name + ' is running', null, '').enabled = false
    menu.addItemWithTitleActionKeyEquivalent(detail, null, '').enabled = false
    menu.addItemWithTitleActionKeyEquivalent('Process ' + argv[1], null, '').enabled = false
    menu.addItem($.NSMenuItem.separatorItem)
    const quit = menu.addItemWithTitleActionKeyEquivalent('Quit ' + name, 'quitService:', '')
    const input = $.NSFileHandle.fileHandleWithStandardInput
    const send = value => $.NSFileHandle.fileHandleWithStandardOutput.writeData(
        $(value).dataUsingEncoding($.NSUTF8StringEncoding))
    ObjC.registerSubclass({
        name: 'CharisMenuTarget',
        methods: {
            'quitService:': {types: ['void', ['id']], implementation: function(sender) {
                sender.enabled = false
                item.button.toolTip = name + ' is stopping'
                send('Q')
            }},
            'parentClosed:': {types: ['void', ['id']], implementation: function(_) {
                $.exit(0)
            }}
        }
    })
    const target = $.CharisMenuTarget.alloc.init
    quit.target = target
    item.menu = menu
    $.NSNotificationCenter.defaultCenter.addObserverSelectorNameObject(
        target, 'parentClosed:', $.NSFileHandleReadCompletionNotification, input)
    input.readInBackgroundAndNotify
    app.finishLaunching
    send('R')
    app.run
}
