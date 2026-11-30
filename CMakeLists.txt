cmake_minimum_required(VERSION 3.18)
project(AudioVideoEngine LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

add_library(audio_engine STATIC
    src/lmsAdaptiveFilter.cpp
)

target_include_directories(audio_engine
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
)

if(CMAKE_SYSTEM_NAME STREQUAL "Linux" OR CMAKE_SYSTEM_NAME STREQUAL "FreeBSD")
    add_executable(audio_video_engine
        src/main.cpp
        src/LinuxCamera.cpp
    )

    target_link_libraries(audio_video_engine
        PRIVATE
            audio_engine
    )

    target_include_directories(audio_video_engine
        PRIVATE
            ${CMAKE_CURRENT_SOURCE_DIR}/include
    )

elseif(ANDROID)
    add_library(audio_video_engine SHARED
        src/main.cpp
        src/AndroidCamera.cpp
    )

    target_link_libraries(audio_video_engine
        PRIVATE
            audio_engine
            log
    )

    target_include_directories(audio_video_engine
        PRIVATE
            ${CMAKE_CURRENT_SOURCE_DIR}/include
    )

elseif(APPLE)
    add_library(audio_video_engine STATIC
        src/main.cpp
        src/IOSCamera.mm
    )

    target_link_libraries(audio_video_engine
        PRIVATE
            audio_engine
    )

    target_include_directories(audio_video_engine
        PRIVATE
            ${CMAKE_CURRENT_SOURCE_DIR}/include
    )

else()
    message(FATAL_ERROR "Unsupported target platform. This standalone project currently supports Linux, Android, and Apple platforms.")
endif()

# Optional Python bridge (microphone capture for Annon): cmake -DBUILD_PYTHON_BINDINGS=ON
option(BUILD_PYTHON_BINDINGS "Build the AudioVideoEngineCPP pybind11 module" OFF)
if(BUILD_PYTHON_BINDINGS AND CMAKE_SYSTEM_NAME STREQUAL "Linux")
    find_package(Python COMPONENTS Interpreter Development REQUIRED)
    find_package(pybind11 CONFIG REQUIRED)
    find_package(ALSA REQUIRED)
    pybind11_add_module(AudioVideoEngineCPP src/pybind_wrapper.cpp src/flir_boson_wrapper.cpp)
    target_include_directories(AudioVideoEngineCPP PRIVATE include src)
    target_link_libraries(AudioVideoEngineCPP PRIVATE ALSA::ALSA)
endif()

option(BUILD_TESTS "Build unit tests" OFF)
if(BUILD_TESTS AND CMAKE_SYSTEM_NAME STREQUAL "Linux")
    find_package(ALSA REQUIRED)
    find_package(Threads REQUIRED)
    enable_testing()
    add_executable(audio_input_driver_test tests/audio_input_driver_test.cpp)
    target_link_libraries(audio_input_driver_test PRIVATE ALSA::ALSA Threads::Threads)
    add_test(NAME audio_input_driver_test COMMAND audio_input_driver_test)
endif()
