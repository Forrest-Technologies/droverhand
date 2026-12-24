# Builds the native code that works without React Native, together with its checks. See run.sh.
cmake_minimum_required(VERSION 3.25)
project(DroverNativeCheck LANGUAGES CXX)

find_package(PkgConfig REQUIRED)
pkg_check_modules(NEEDS REQUIRED IMPORTED_TARGET gtk4 gio-unix-2.0 libsoup-3.0>=3.4 libsecret-1>=0.20)
find_package(Threads REQUIRED)

add_executable(native_check NativeCheck.cpp ../Files.cpp ../Helper.cpp ../Keys.cpp ../Network.cpp ../Secrets.cpp)
target_compile_features(native_check PRIVATE cxx_std_20)
target_include_directories(native_check PRIVATE ..)
target_compile_options(native_check PRIVATE -Wall -Wextra -Werror -O1 -g -fsanitize=address,undefined -fno-sanitize-recover=all)
target_link_options(native_check PRIVATE -fsanitize=address,undefined)
target_link_libraries(native_check PRIVATE PkgConfig::NEEDS Threads::Threads)
