import SwiftUI

enum RunDisplay: CaseIterable {
    case running, waiting, stale

    init(_ phase: RunPhase, stale: Bool) {
        self = stale ? .stale : (phase == .running ? .running : .waiting)
    }

    var title: String {
        switch self {
        case .running: "Running"
        case .waiting: "Waiting"
        case .stale: "Status out of date"
        }
    }

    var label: String { "DroverHand, " + title }
}

// Front Office roles from client/assets/front-office.json, also used by src/theme.ts.
// The island always has a black background, even with the light appearance.
struct RunPalette {
    let scheme: ColorScheme
    private func color(_ dark: Int, _ light: Int) -> Color {
        let rgb = scheme == .dark ? dark : light
        return Color(
            red: Double(rgb >> 16) / 255,
            green: Double((rgb >> 8) & 255) / 255,
            blue: Double(rgb & 255) / 255
        )
    }

    var panel: Color { color(0x121213, 0xF8F8F9) }
    var secondary: Color { color(0xAAAAB0, 0x515156) }

    func ink(_ display: RunDisplay) -> Color {
        switch display {
        case .running: color(0x6BD8DE, 0x006A70)
        case .waiting: color(0xEDC16C, 0x815107)
        case .stale: secondary
        }
    }
}

// A cut-corner bot head. Its visor changes shape even in monochrome.
struct RunMark: Shape {
    let display: RunDisplay

    func path(in rect: CGRect) -> Path {
        var path = Path()
        path.addLines([CGPoint(x: 4, y: 3), CGPoint(x: 20, y: 3), CGPoint(x: 24, y: 7),
                       CGPoint(x: 24, y: 17), CGPoint(x: 20, y: 21), CGPoint(x: 4, y: 21),
                       CGPoint(x: 0, y: 17), CGPoint(x: 0, y: 7)])
        path.closeSubpath()
        switch display {
        case .running:
            for x in [5, 12] {
                path.addLines([CGPoint(x: x, y: 7), CGPoint(x: x + 4, y: 7),
                               CGPoint(x: x + 8, y: 12), CGPoint(x: x + 4, y: 17),
                               CGPoint(x: x, y: 17), CGPoint(x: x + 4, y: 12)])
                path.closeSubpath()
            }
        case .waiting:
            path.addRect(CGRect(x: 7, y: 7, width: 4, height: 10))
            path.addRect(CGRect(x: 13, y: 7, width: 4, height: 10))
        case .stale:
            path.addRect(CGRect(x: 5, y: 10, width: 14, height: 4))
        }
        let scale = min(rect.width, rect.height) / 24
        return path.applying(CGAffineTransform(translationX: rect.midX - 12 * scale,
                                              y: rect.midY - 12 * scale).scaledBy(x: scale, y: scale))
    }
}

struct RunIcon: View {
    let display: RunDisplay
    var palette = RunPalette(scheme: .dark)

    var body: some View {
        RunMark(display: display)
            .fill(palette.ink(display), style: FillStyle(eoFill: true))
            .aspectRatio(1, contentMode: .fit)
            .accessibilityLabel(display.label)
    }
}

struct RunSummary: View {
    let display: RunDisplay
    let palette: RunPalette
    @ScaledMetric(relativeTo: .title) private var iconSize = 32.0

    var body: some View {
        HStack {
            RunIcon(display: display, palette: palette)
                .frame(width: iconSize, height: iconSize)
            VStack(alignment: .leading) {
                Text("DroverHand").font(.subheadline).foregroundStyle(palette.secondary)
                Text(display.title).font(.headline).foregroundStyle(palette.ink(display))
            }
            Spacer(minLength: 0)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(display.label)
    }
}
