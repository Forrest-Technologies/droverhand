#pragma once

#include "Reply.h"

#include <cstdint>
#include <map>
#include <string>

namespace drover {

struct PickedFile {
    std::string id;
    std::string name;
    int64_t size = 0;
    std::string contentType;
    int width = 0;
    int height = 0;
};

/// Files that a person chose. Each stays open until it is released, so no other file can take its
/// place. These throw std::runtime_error with words for the person.
class HeldFiles {
public:
    static HeldFiles &shared();
    PickedFile hold(const std::string &path);
    std::string read(const std::string &id, int64_t offset, int64_t length);
    void release(const std::string &id);

private:
    class Descriptor {
    public:
        explicit Descriptor(int number) : number_(number) {}
        Descriptor(Descriptor &&other) noexcept : number_(other.number_) { other.number_ = -1; }
        Descriptor &operator=(Descriptor &&) = delete;
        ~Descriptor();
        int number() const { return number_; }

    private:
        int number_;
    };
    std::map<std::string, Descriptor> files_;
};

/// A plain file name without folders and control characters.
std::string safeName(const std::string &name);

/// Writes the whole file on another thread, or leaves the old one as it was. Replies there.
void saveFile(const std::string &path, std::string data, Reply<> reply);

} // namespace drover
