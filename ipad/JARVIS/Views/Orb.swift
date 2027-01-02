import SwiftUI

/// The light that shows what JARVIS is doing. It breathes while JARVIS waits, turns while it works, and moves with
/// the voices.
struct Orb: View {
    let mood: Mood
    let voices: Voices

    @Environment(\.accessibilityReduceMotion) private var still
    @Environment(\.self) private var surroundings
    @State private var motion = Motion()

    var body: some View {
        TimelineView(.animation(minimumInterval: mood.lively ? nil : 1 / 12)) { now in
            Canvas { canvas, size in
                motion.go(on: now.date, to: mood.color.resolve(in: surroundings), pace: still ? 0 : mood.pace)
                paint(canvas, size, now.date)
            }
        }
        .aspectRatio(1, contentMode: .fit)
        // The words beside it say the same.
        .accessibilityHidden(true)
    }

    private func paint(_ canvas: GraphicsContext, _ size: CGSize, _ now: Date) {
        let x: Double = size.width / 2
        let y: Double = size.height / 2
        let radius: Double = min(x, y) - 2
        let centre = CGPoint(x: x, y: y)
        let color = motion.color
        let level = voices.level(0, at: now)
        let breath = 0.5 - 0.5 * cos(motion.angle * 2 * .pi / 180)

        func circle(_ share: Double) -> Path {
            let wide = radius * share
            return Path(ellipseIn: CGRect(x: x - wide, y: y - wide, width: 2 * wide, height: 2 * wide))
        }
        /// A line that points away from the middle; in degrees, clockwise from the top.
        func ray(_ direction: Double, from inner: Double, to outer: Double) -> Path {
            let angle = direction * .pi / 180
            let right = radius * sin(angle)
            let up = radius * cos(angle)
            return Path { path in
                path.move(to: CGPoint(x: x + right * inner, y: y - up * inner))
                path.addLine(to: CGPoint(x: x + right * outer, y: y - up * outer))
            }
        }
        func arc(_ share: Double, from begin: Double, _ length: Double) -> Path {
            Path { path in
                path.addArc(
                    center: centre, radius: radius * share, startAngle: .degrees(begin - 90),
                    endAngle: .degrees(begin - 90 + length), clockwise: false)
            }
        }
        func light(_ share: Double, _ stops: [(Double, Color)]) {
            let gradient = Gradient(stops: stops.map { Gradient.Stop(color: $0.1, location: $0.0) })
            canvas.fill(
                circle(share),
                with: .radialGradient(gradient, center: centre, startRadius: 0, endRadius: radius * share))
        }

        light(
            1,
            [
                (0, color.opacity(0.16 + 0.10 * breath + 0.2 * level)),
                (0.75, color.opacity(0.04)),
                (1, color.opacity(0)),
            ])

        var ticks = Path()
        for number in 0..<60 {
            let direction = Double(number) * 6 + 0.2 * motion.angle
            ticks.addPath(ray(direction, from: number.isMultiple(of: 5) ? 0.87 : 0.90, to: 0.94))
        }
        canvas.stroke(ticks, with: .color(color.opacity(0.45)), lineWidth: 1.2)

        for begin in [0.0, 180] {
            canvas.stroke(arc(0.83, from: begin + motion.angle, 110), with: .color(color.opacity(0.85)), lineWidth: 3)
        }
        for begin in [0.0, 120, 240] {
            canvas.stroke(
                arc(0.75, from: begin - 1.6 * motion.angle, 45), with: .color(color.opacity(0.5)), lineWidth: 2)
        }
        canvas.stroke(circle(0.83), with: .color(color.opacity(0.18)), lineWidth: 1)

        // The voices of the last second: the newest at the bottom, on both sides alike.
        let half = 36
        var bars = Path()
        for number in 0..<half {
            let away = 180 * (Double(half - number) - 0.5) / Double(half)
            let level = voices.level(Double(number), at: now)
            for direction in [away, -away] {
                bars.addPath(ray(direction, from: 0.52, to: 0.535 + 0.15 * level))
            }
        }
        canvas.stroke(bars, with: .color(color.opacity(0.8)), style: StrokeStyle(lineWidth: 2.6, lineCap: .round))

        let strength = 0.12 + 0.2 * breath + 0.6 * level
        light(
            0.44 + 0.06 * level,
            [
                (0, .white.opacity(0.35 + 0.6 * strength)),
                (0.25, color.opacity(0.45 + 0.5 * strength)),
                (0.7, color.opacity(0.10 + 0.25 * strength)),
                (1, color.opacity(0)),
            ])
        canvas.draw(
            Text("JARVIS")
                .font(.system(size: radius * 0.115, weight: .semibold))
                .tracking(radius * 0.035)
                .foregroundStyle(.bright),
            // The space behind the last letter counts as well.
            at: CGPoint(x: x + radius * 0.0175, y: y))
    }
}

/// Where the light is in its movement. Nothing about it changes at once.
private final class Motion {
    private(set) var angle = 0.0
    private(set) var color = Color.rest
    private var shade: Color.Resolved?
    private var pace = 0.3
    private var last: Date?

    func go(on now: Date, to wanted: Color.Resolved, pace wantedPace: Double) {
        let passed = min(max(last.map { now.timeIntervalSince($0) } ?? 0, 0), 0.2)
        last = now
        pace += (wantedPace - pace) * min(1, 5 * passed)
        angle = (angle + 90 * pace * passed).truncatingRemainder(dividingBy: 3600)
        var shade = self.shade ?? wanted
        let share = Float(min(1, 6 * passed))
        shade.red += (wanted.red - shade.red) * share
        shade.green += (wanted.green - shade.green) * share
        shade.blue += (wanted.blue - shade.blue) * share
        self.shade = shade
        color = Color(shade)
    }
}

/// The voices of the last seconds, the newest on the right.
struct Waveform: View {
    let color: Color
    let voices: Voices
    let moving: Bool

    var body: some View {
        TimelineView(.animation(paused: !moving)) { now in
            Canvas { canvas, size in
                let step = 5.0
                var bars = Path()
                for number in 0..<Int(size.width / step) {
                    let x = size.width - (Double(number) + 0.5) * step
                    let height = max(1, voices.level(Double(number), at: now.date) * size.height / 2)
                    bars.move(to: CGPoint(x: x, y: size.height / 2 - height))
                    bars.addLine(to: CGPoint(x: x, y: size.height / 2 + height))
                }
                canvas.stroke(
                    bars,
                    with: .linearGradient(
                        Gradient(colors: [color.opacity(0.1), color]), startPoint: .zero,
                        endPoint: CGPoint(x: size.width, y: 0)),
                    style: StrokeStyle(lineWidth: 2.4, lineCap: .round))
            }
        }
        .frame(height: 44)
        .accessibilityHidden(true)
    }
}
