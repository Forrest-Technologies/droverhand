#pragma once

// client/windows/tools/build.ps1 passes the release version. A plain Visual Studio build uses this one.
#ifndef DROVER_VERSION
#define DROVER_VERSION "0.0.0"
#define DROVER_VERSION_NUMBERS 0,0,0,0
#endif

#ifdef _M_ARM64
#define DROVER_ARCHITECTURE "ARM64"
#else
#define DROVER_ARCHITECTURE "x64"
#endif
