cmake_minimum_required(VERSION 3.13)

# Builds libappmodules.so, which registers the Java TurboModule provider.
# React Native 0.88 bridgeless startup cannot find core modules such as
# DeviceInfo unless this library is loaded.
project(appmodules)

include(${REACT_ANDROID_DIR}/cmake-utils/ReactNative-application.cmake)
