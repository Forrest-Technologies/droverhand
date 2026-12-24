// A window with common controls, which writes down what reached it. check.py uses it by the screen.
import AppKit

let log = FileHandle(forWritingAtPath: CommandLine.arguments[1])!

func say(_ text: String) {
  log.seekToEndOfFile()
  log.write((text + "\n").data(using: .utf8)!)
}

final class Pad: NSView {
  private var box = NSRect(x: 20, y: 20, width: 40, height: 40)
  private var holds = false
  override var isFlipped: Bool { true }
  override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

  override func draw(_ dirty: NSRect) {
    NSColor.darkGray.setFill()
    bounds.fill()
    NSColor.systemOrange.setFill()
    box.fill()
  }

  override func mouseDown(with event: NSEvent) {
    holds = box.contains(convert(event.locationInWindow, from: nil))
  }

  override func mouseDragged(with event: NSEvent) {
    guard holds else { return }
    let place = convert(event.locationInWindow, from: nil)
    box.origin = NSPoint(x: place.x - 20, y: place.y - 20)
    needsDisplay = true
  }

  override func mouseUp(with event: NSEvent) { say("box \(Int(box.minX)),\(Int(box.minY))") }
}

final class Fixture: NSObject, NSApplicationDelegate, NSTableViewDataSource, NSTableViewDelegate,
  NSTextFieldDelegate, NSTextViewDelegate
{
  private let window = NSWindow(
    contentRect: NSRect(x: 100, y: 100, width: 760, height: 560),
    styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
  private let table = NSTableView()

  @objc func used(_ control: NSControl) {
    let value = (control as? NSPopUpButton)?.titleOfSelectedItem ?? control.stringValue
    say("\(control.accessibilityLabel() ?? "") \(value)")
  }
  @objc func chose(_ item: NSMenuItem) { say("menu \(item.title)") }
  @objc func scrolled() { say("scrolled") }
  @objc func opened() { say("opened \(table.clickedRow)") }

  func controlTextDidChange(_ change: Notification) {
    let field = change.object as! NSTextField
    say("\(field.accessibilityLabel() ?? "") \(field.stringValue)")
  }
  func textDidChange(_ change: Notification) {
    say("Notes \((change.object as! NSTextView).string.replacingOccurrences(of: "\n", with: "/"))")
  }

  func numberOfRows(in table: NSTableView) -> Int { 600 }
  func tableView(_ table: NSTableView, viewFor column: NSTableColumn?, row: Int) -> NSView? {
    NSTextField(labelWithString: "Row \(row)")
  }
  func tableViewSelectionDidChange(_ change: Notification) {
    say("rows \(table.selectedRowIndexes.map(String.init).joined(separator: ","))")
  }

  private func menu(_ title: String, _ items: [(String, String)]) -> NSMenuItem {
    let menu = NSMenu(title: title)
    for (name, key) in items {
      menu.addItem(withTitle: name, action: #selector(chose(_:)), keyEquivalent: key).target = self
    }
    let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
    item.submenu = menu
    return item
  }

  private func put(_ view: NSView, _ name: String, _ frame: NSRect) {
    view.setAccessibilityLabel(name)
    view.frame = frame
    window.contentView!.addSubview(view)
    if let control = view as? NSControl, !(view is NSTextField) {
      control.target = self
      control.action = #selector(used(_:))
    }
    (view as? NSTextField)?.delegate = self
  }

  private func scroll(_ view: NSView, _ frame: NSRect) {
    let scroll = NSScrollView(frame: frame)
    scroll.documentView = view
    scroll.hasVerticalScroller = true
    window.contentView!.addSubview(scroll)
  }

  func applicationDidFinishLaunching(_ note: Notification) {
    let bar = NSMenu()
    bar.addItem(menu("Fixture", [("About", "")]))
    let file = menu("File", [("Export Report…", "e"), ("Save Copy", "s"), ("Empty Trash…", "")])
    file.submenu!.addItem(menu("Share", [("Copy Link", "")]))
    bar.addItem(file)
    NSApp.mainMenu = bar

    put(NSTextField(string: ""), "Name", NSRect(x: 20, y: 510, width: 200, height: 24))
    put(NSSecureTextField(string: ""), "Secret", NSRect(x: 240, y: 510, width: 200, height: 24))
    let press = NSButton(title: "Press me", target: nil, action: nil)
    put(press, "Press me", NSRect(x: 460, y: 508, width: 100, height: 28))
    let color = NSPopUpButton()
    color.addItems(withTitles: ["Red", "Green", "Blue"])
    put(color, "Color", NSRect(x: 20, y: 470, width: 120, height: 26))
    let level = NSSlider(value: 10, minValue: 0, maxValue: 100, target: nil, action: nil)
    put(level, "Level", NSRect(x: 160, y: 470, width: 200, height: 24))
    let notes = NSTextView(frame: NSRect(x: 0, y: 0, width: 340, height: 100))
    notes.setAccessibilityLabel("Notes")
    notes.delegate = self
    scroll(notes, NSRect(x: 20, y: 350, width: 340, height: 100))
    put(Pad(), "Pad", NSRect(x: 20, y: 20, width: 340, height: 310))
    table.addTableColumn(NSTableColumn(identifier: .init("row")))
    table.headerView = nil
    table.allowsMultipleSelection = true
    table.dataSource = self
    table.delegate = self
    table.target = self
    table.doubleAction = #selector(opened)
    scroll(table, NSRect(x: 380, y: 20, width: 340, height: 430))
    table.enclosingScrollView!.contentView.postsBoundsChangedNotifications = true
    NotificationCenter.default.addObserver(
      self, selector: #selector(scrolled), name: NSView.boundsDidChangeNotification,
      object: table.enclosingScrollView!.contentView)
    window.title = "Screen fixture"
    window.orderFront(nil)
    say("ready")
  }
}

let fixture = Fixture()
NSApplication.shared.setActivationPolicy(.regular)
NSApplication.shared.delegate = fixture
NSApplication.shared.run()
