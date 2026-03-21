import SwiftUI

// MARK: - Ghostty-inspired dark theme (Catppuccin Mocha palette)

enum GouziTheme {
    // Base
    static let background   = Color(hex: 0x1E1E2E)
    static let surface      = Color(hex: 0x313244)
    static let surfaceHover = Color(hex: 0x45475A)
    static let overlay      = Color(hex: 0x585B70)

    // Text
    static let text         = Color(hex: 0xCDD6F4)
    static let subtext      = Color(hex: 0xA6ADC8)
    static let dimText      = Color(hex: 0x6C7086)

    // Accent
    static let accent       = Color(hex: 0x89B4FA)  // blue
    static let green        = Color(hex: 0xA6E3A1)
    static let red          = Color(hex: 0xF38BA8)
    static let yellow       = Color(hex: 0xF9E2AF)
    static let mauve        = Color(hex: 0xCBA6F7)

    // Chat bubbles
    static let userBubble      = Color(hex: 0x89B4FA).opacity(0.15)
    static let assistantBubble = Color(hex: 0x313244)

    // Fonts — monospace for that terminal feel
    static let monoBody  = Font.system(.body, design: .monospaced)
    static let monoSmall = Font.system(.caption, design: .monospaced)
    static let titleFont = Font.system(.title3, design: .rounded).bold()

    // Corner radius
    static let bubbleRadius: CGFloat = 12
    static let cardRadius: CGFloat = 10
}

// MARK: - Hex Color Extension

extension Color {
    init(hex: UInt, alpha: Double = 1.0) {
        self.init(
            .sRGB,
            red:   Double((hex >> 16) & 0xFF) / 255,
            green: Double((hex >> 8)  & 0xFF) / 255,
            blue:  Double( hex        & 0xFF) / 255,
            opacity: alpha
        )
    }
}
