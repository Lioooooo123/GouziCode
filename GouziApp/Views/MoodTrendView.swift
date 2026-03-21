import SwiftUI
import Charts

struct MoodTrendView: View {
    let points: [MoodTrendPoint]

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("情绪趋势（最近 30 天）")
                .font(GouziTheme.monoBody)
                .foregroundColor(GouziTheme.text)

            if points.isEmpty {
                Text("暂无数据")
                    .font(GouziTheme.monoSmall)
                    .foregroundColor(GouziTheme.dimText)
            } else {
                Chart(points) { point in
                    if let date = moodDate(point.date) {
                        LineMark(
                            x: .value("Date", date),
                            y: .value("Intensity", point.avg_intensity)
                        )
                        .interpolationMethod(.catmullRom)
                        .foregroundStyle(GouziTheme.accent)

                        AreaMark(
                            x: .value("Date", date),
                            y: .value("Intensity", point.avg_intensity)
                        )
                        .interpolationMethod(.catmullRom)
                        .foregroundStyle(
                            LinearGradient(
                                colors: [GouziTheme.accent.opacity(0.25), .clear],
                                startPoint: .top,
                                endPoint: .bottom
                            )
                        )
                    }
                }
                .chartYScale(domain: 0...5)
                .frame(height: 180)
            }
        }
        .padding(12)
        .background(
            RoundedRectangle(cornerRadius: GouziTheme.cardRadius)
                .fill(GouziTheme.surface.opacity(0.8))
        )
    }
}

private func moodDate(_ text: String) -> Date? {
    let fmt = DateFormatter()
    fmt.dateFormat = "yyyy-MM-dd"
    fmt.locale = Locale(identifier: "en_US_POSIX")
    return fmt.date(from: text)
}
