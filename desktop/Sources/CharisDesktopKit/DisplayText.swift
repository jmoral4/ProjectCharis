import Foundation

// Display only. Approval and placement commands use the original Core values.
public func displayText(_ raw: String, multiline: Bool = false) -> String {
    var text = ""
    for scalar in raw.unicodeScalars {
        switch scalar.properties.generalCategory {
        case .control where multiline && scalar.value == 10:
            text.append("\n")
        case .control, .format, .lineSeparator, .paragraphSeparator:
            text += String(format: "\u{27E6}U+%04X\u{27E7}", scalar.value)
        default:
            if scalar.value == 0x27E6 { text.append("\u{27E6}") }
            text.unicodeScalars.append(scalar)
        }
    }
    return text
}
