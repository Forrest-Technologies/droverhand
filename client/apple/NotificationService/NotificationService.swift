import Security
import UserNotifications

private enum StorageError: Error { case unavailable }

private func read(_ account: String) throws -> String? {
    guard let id = Bundle.main.bundleIdentifier, id.hasSuffix(".NotificationService") else {
        throw StorageError.unavailable
    }
    let query: [CFString: Any] = [
        kSecClass: kSecClassGenericPassword,
        kSecAttrService: String(id.dropLast(".NotificationService".count)),
        kSecAttrAccount: account, kSecReturnData: true,
    ]
    var value: CFTypeRef?
    let status = SecItemCopyMatching(query as CFDictionary, &value)
    if status == errSecItemNotFound { return nil }
    guard status == errSecSuccess, let data = value as? Data,
          let text = String(data: data, encoding: .utf8) else { throw StorageError.unavailable }
    return text
}

private struct Settings: Equatable {
    let registration: Registration
    let detailed: Bool

    init?() throws {
        guard let raw = try read("drover.push.preview") else { return nil }
        registration = try JSONDecoder().decode(Registration.self, from: Data(raw.utf8))
        guard try read("drover.native.origin") == registration.origin,
              try read(registration.consent) == "on" else { return nil }
        let level = try read(registration.level) ?? "standard"
        guard level == "standard" || level == "detailed" else { return nil }
        detailed = level == "detailed"
    }
}

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

@objc(DroverNotificationService)
final class NotificationService: UNNotificationServiceExtension {
    private let lock = NSLock()
    private var fallback: UNNotificationContent?
    private var handler: ((UNNotificationContent) -> Void)?

    override func didReceive(_ request: UNNotificationRequest,
                             withContentHandler deliver: @escaping (UNNotificationContent) -> Void) {
        lock.lock()
        fallback = request.content
        handler = deliver
        lock.unlock()
        let info = request.content.userInfo
        let wake = info["data"] as? [AnyHashable: Any] ?? info["body"] as? [AnyHashable: Any] ?? info
        guard wake["kind"] as? String == "wake", let reference = wake["reference"] as? String,
              let settings = try? Settings(),
              let lookup = settings.registration.request(reference: reference, detailed: settings.detailed)
        else { return finish() }

        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        config.timeoutIntervalForResource = 8
        let session = URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
        session.dataTask(with: lookup) { data, response, error in
            guard error == nil, (response as? HTTPURLResponse)?.statusCode == 200,
                  let data, data.count <= 32768,
                  let preview = try? JSONDecoder().decode(Preview.self, from: data),
                  let message = preview.message(detailed: settings.detailed),
                  let content = request.content.mutableCopy() as? UNMutableNotificationContent
            else { return self.finish() }
            content.title = message.title
            content.body = message.body
            if let head = message.head, let source = Bundle.main.url(forResource: "head-\(head)", withExtension: "png") {
                let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".png")
                if let attachment = try? Self.attach(source, file) { content.attachments = [attachment] }
            }
            self.finish((try? Settings()) == settings ? content : nil)
        }.resume()
        session.finishTasksAndInvalidate()
    }

    private static func attach(_ source: URL, _ file: URL) throws -> UNNotificationAttachment {
        try FileManager.default.copyItem(at: source, to: file)
        do { return try UNNotificationAttachment(identifier: "bot", url: file) }
        catch {
            try? FileManager.default.removeItem(at: file)
            throw error
        }
    }

    override func serviceExtensionTimeWillExpire() { finish() }

    private func finish(_ content: UNNotificationContent? = nil) {
        lock.lock()
        let send = handler
        let result = content ?? fallback
        handler = nil
        lock.unlock()
        if let result { send?(result) }
    }
}
