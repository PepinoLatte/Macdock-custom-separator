import AppKit
let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
DispatchQueue.main.async { exit(0) }
app.run()
