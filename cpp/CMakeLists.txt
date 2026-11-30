cmake_minimum_required(VERSION 3.16)
project(zhouruler CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()

# Windows 下静态链接 CRT，生成的 exe 拷走就能跑
if(MSVC)
    add_compile_options(/utf-8 /W3)
    set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
endif()

add_executable(zhouruler_proxy
    src/main.cpp
    src/engine.cpp
    # cpp-httplib 在这里是 .h + .cpp 拆开的（llama.cpp 的裁剪版）。
    # httplib.h 只有声明，实现全在 httplib.cpp 里，必须一起编译，
    # 否则链接报一堆 LNK2019: 无法解析的外部符号 httplib::Server::*。
    third_party/httplib.cpp
)

target_include_directories(zhouruler_proxy PRIVATE third_party)

# httplib 需要 ws2_32，Linux 上要 pthread
if(WIN32)
    target_link_libraries(zhouruler_proxy PRIVATE ws2_32)
else()
    find_package(Threads REQUIRED)
    target_link_libraries(zhouruler_proxy PRIVATE Threads::Threads)
endif()

# 编译后把规则文件拷到 exe 旁边，省得用户手动放
add_custom_command(TARGET zhouruler_proxy POST_BUILD
    COMMAND ${CMAKE_COMMAND} -E copy_directory
            ${CMAKE_CURRENT_SOURCE_DIR}/rules
            $<TARGET_FILE_DIR:zhouruler_proxy>/rules
    COMMENT "复制规则文件到输出目录"
)
