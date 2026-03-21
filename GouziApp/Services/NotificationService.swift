import Foundation
import UserNotifications

/// Handles macOS local notifications for proactive messages.
final class NotificationService {
    static let shared = NotificationService()

    private var available = false

    private init() {
        // UNUserNotificationCenter crashes without a proper app bundle (e.g. swift run).
        available = Bundle.main.bundleIdentifier != nil
    }

    func requestPermission() {
        guard available else { return }
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { granted, error in
            if let error {
                print("Notification permission error: \(error)")
            }
        }
    }

    func sendNotification(title: String = "狗子", body: String) {
        guard available else {
            print("[Notification] \(title): \(body)")
            return
        }

        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        content.sound = .default

        let request = UNNotificationRequest(
            identifier: UUID().uuidString,
            content: content,
            trigger: nil
        )

        UNUserNotificationCenter.current().add(request)
    }
}
