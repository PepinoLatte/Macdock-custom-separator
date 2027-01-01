import AppKit
import Foundation
let args = CommandLine.arguments
if args.count < 3 { exit(64) }
guard let img = NSImage(contentsOfFile: args[1]) else { exit(65) }
let ok = NSWorkspace.shared.setIcon(img, forFile: args[2], options: [])
exit(ok ? 0 : 1)
