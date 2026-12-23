#include "Files.h"

#include <algorithm>
#include <array>
#include <cerrno>
#include <stdexcept>
#include <thread>

#include <fcntl.h>
#include <gdk-pixbuf/gdk-pixbuf.h>
#include <gio/gio.h>
#include <sys/stat.h>
#include <unistd.h>

namespace drover {

namespace {

constexpr int64_t kChunk = 64 * 1024;
constexpr size_t kLongestName = 180;
constexpr char kUnreadable[] = "The file could not be read.";
constexpr char kUnsaved[] = "The file could not be saved.";

/// Fewer bytes than asked for only at the end of the file, -1 for a problem.
ssize_t readAt(int file, char *data, size_t size, int64_t offset) {
    size_t have = 0;
    while (have < size) {
        const ssize_t part = pread(file, data + have, size - have, offset + static_cast<int64_t>(have));
        if (part < 0 && errno == EINTR) continue;
        if (part < 0) return -1;
        if (part == 0) break;
        have += static_cast<size_t>(part);
    }
    return static_cast<ssize_t>(have);
}

std::string contentType(int file, const std::string &name) {
    std::array<char, 4096> start;
    const ssize_t size = std::max<ssize_t>(readAt(file, start.data(), start.size(), 0), 0);
    const Text guessed(g_content_type_guess(name.c_str(), reinterpret_cast<const guchar *>(start.data()), static_cast<gsize>(size), nullptr));
    const Text type(g_content_type_get_mime_type(guessed.get()));
    return type ? type.get() : "";
}

} // namespace

HeldFiles &HeldFiles::shared() {
    static HeldFiles files;
    return files;
}

HeldFiles::Descriptor::~Descriptor() {
    if (number_ >= 0) close(number_);
}

PickedFile HeldFiles::hold(const std::string &path) {
    // Without O_NONBLOCK, opening a named pipe would hold up the window.
    Descriptor file(open(path.c_str(), O_RDONLY | O_CLOEXEC | O_NONBLOCK));
    struct stat about {};
    if (file.number() < 0 || fstat(file.number(), &about) || !S_ISREG(about.st_mode)) throw std::runtime_error(kUnreadable);
    const Text id(g_uuid_string_random());
    const Text name(g_filename_display_basename(path.c_str()));
    PickedFile picked{id.get(), name.get(), about.st_size, contentType(file.number(), name.get())};
    if (picked.contentType.starts_with("image/")) {
        // The open file and not the path, which can name another file by now.
        const std::string held = "/proc/self/fd/" + std::to_string(file.number());
        if (!gdk_pixbuf_get_file_info(held.c_str(), &picked.width, &picked.height)) picked.width = picked.height = 0;
    }
    files_.emplace(picked.id, std::move(file));
    return picked;
}

std::string HeldFiles::read(const std::string &id, int64_t offset, int64_t length) {
    const auto found = files_.find(id);
    if (found == files_.end()) throw std::runtime_error("The file is no longer available.");
    if (offset < 0 || length <= 0 || length > kChunk) throw std::runtime_error(kUnreadable);
    std::string data(static_cast<size_t>(length), '\0');
    const ssize_t size = readAt(found->second.number(), data.data(), data.size(), offset);
    if (size < 0) throw std::runtime_error(kUnreadable);
    data.resize(static_cast<size_t>(size));
    return data;
}

void HeldFiles::release(const std::string &id) { files_.erase(id); }

std::string safeName(const std::string &name) {
    const Text valid(g_utf8_make_valid(name.data(), static_cast<gssize>(name.size())));
    std::string out(valid.get());
    if (const auto split = out.find_last_of("/\\"); split != std::string::npos) out.erase(0, split + 1);
    std::replace_if(out.begin(), out.end(), [](unsigned char c) { return c < 0x20 || c == 0x7f; }, '_');
    // A leading dot would hide the file from the person who saves it.
    out.erase(0, out.find_first_not_of(". "));
    if (out.size() > kLongestName) {
        size_t cut = out.size() - kLongestName;
        // Not in the middle of a character.
        while (cut < out.size() && (static_cast<unsigned char>(out[cut]) & 0xc0) == 0x80) cut++;
        out.erase(0, cut);
    }
    return out.empty() ? "download" : out;
}

void saveFile(const std::string &path, std::string data, Reply<> reply) {
    std::thread([path, data = std::move(data), reply = std::move(reply)] {
        // The new file does not take over who could read the old one, so only this account can.
        const bool saved = g_file_set_contents_full(path.c_str(), data.data(), static_cast<gssize>(data.size()), G_FILE_SET_CONTENTS_CONSISTENT, 0600, nullptr);
        if (saved) reply.done();
        else reply.failed(kUnsaved);
    }).detach();
}

} // namespace drover
