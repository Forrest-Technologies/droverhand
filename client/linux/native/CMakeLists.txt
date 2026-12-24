# The app's native modules. Basalt compiles them into its own program; ../build.sh passes the
# parent folder as BASALT_PACKAGES. tests/CMakeLists.txt builds the parts without React Native alone.
find_package(PkgConfig REQUIRED)
pkg_check_modules(DROVER REQUIRED IMPORTED_TARGET GLOBAL libsoup-3.0>=3.4 libsecret-1>=0.20 gio-unix-2.0)

if(NOT DROVER_VERSION MATCHES "^[0-9]+\\.[0-9]+\\.[0-9]+$")
  message(FATAL_ERROR "DROVER_VERSION is not a version: '${DROVER_VERSION}'")
endif()
if(CMAKE_SYSTEM_PROCESSOR STREQUAL "aarch64")
  set(DROVER_ARCHITECTURE "ARM64")
else()
  set(DROVER_ARCHITECTURE "x64")
endif()
configure_file(Version.h.in ${CMAKE_CURRENT_BINARY_DIR}/Version.h @ONLY)

set(DROVER_SOURCES Fields.cpp Files.cpp Helper.cpp Keys.cpp Modules.cpp Network.cpp Secrets.cpp Window.cpp)
list(TRANSFORM DROVER_SOURCES PREPEND ${CMAKE_CURRENT_LIST_DIR}/)
set_property(GLOBAL APPEND PROPERTY BASALT_PACKAGE_GTK_SOURCES ${DROVER_SOURCES})
set_property(GLOBAL APPEND PROPERTY BASALT_PACKAGE_INCLUDES ${CMAKE_CURRENT_LIST_DIR} ${CMAKE_CURRENT_BINARY_DIR})
set_property(GLOBAL APPEND PROPERTY BASALT_PACKAGE_TURBO_MODULES makeDroverTurboModule)
set_property(GLOBAL APPEND PROPERTY BASALT_PACKAGE_GTK_LINK_LIBRARIES PkgConfig::DROVER)
