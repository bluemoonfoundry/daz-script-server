# Standalone C++ tests: std only, no Daz SDK or Qt. Can be configured on its
# own (cmake -S tests/cpp -B build-tests) or via the top-level CMakeLists.
cmake_minimum_required(VERSION 3.22)
if(NOT PROJECT_NAME)
	project(DazScriptServerTests CXX)
	set(CMAKE_CXX_STANDARD 17)
	set(CMAKE_CXX_STANDARD_REQUIRED ON)
	enable_testing()
endif()

add_executable(IrayProgressTests
	test_iray_progress.cpp
	${CMAKE_CURRENT_LIST_DIR}/../../src/IrayProgress.cpp)
target_include_directories(IrayProgressTests PRIVATE ${CMAKE_CURRENT_LIST_DIR}/../../include)
add_test(NAME IrayProgressTests COMMAND IrayProgressTests)

# Lifetime gate that keeps the pane alive for every HTTP worker (qp71). Std only.
find_package(Threads REQUIRED)
add_executable(ServerRunStateTests test_server_run_state.cpp)
target_include_directories(ServerRunStateTests PRIVATE ${CMAKE_CURRENT_LIST_DIR}/../../include)
target_link_libraries(ServerRunStateTests PRIVATE Threads::Threads)
add_test(NAME ServerRunStateTests COMMAND ServerRunStateTests)

# Behavior tests for the async job lifecycle. They compile the real
# AsyncRequestManager, which needs Qt Core (not the Daz SDK). Skipped when no Qt6
# is installed, so the std-only target above still configures anywhere; CI sets
# DAZ_REQUIRE_QT_TESTS=ON so a missing Qt fails the job instead of skipping.
option(DAZ_REQUIRE_QT_TESTS "Fail configuration if Qt6 Core is missing" OFF)
find_package(Qt6 QUIET COMPONENTS Core)
if(Qt6_FOUND)
	add_executable(AsyncLifecycleTests
		test_async_lifecycle.cpp
		${CMAKE_CURRENT_LIST_DIR}/../../src/AsyncRequestManager.cpp
		${CMAKE_CURRENT_LIST_DIR}/../../src/ErrorResponse.cpp
		${CMAKE_CURRENT_LIST_DIR}/../../src/MetricsCollector.cpp)
	target_include_directories(AsyncLifecycleTests PRIVATE ${CMAKE_CURRENT_LIST_DIR}/../../include)
	# DAZ_SDK_MAJOR_VERSION >= 6 selects QJsonDocument in JsonStd.h.
	target_compile_definitions(AsyncLifecycleTests PRIVATE DAZ_SDK_MAJOR_VERSION=6)
	target_link_libraries(AsyncLifecycleTests PRIVATE Qt6::Core)
	add_test(NAME AsyncLifecycleTests COMMAND AsyncLifecycleTests)

	# eix6: broker retention. SceneEventBroker.h is stubbed (no Daz SDK).
	add_executable(RenderProgressTests
		test_render_progress.cpp
		${CMAKE_CURRENT_LIST_DIR}/../../src/RenderProgressBroker.cpp
		${CMAKE_CURRENT_LIST_DIR}/../../src/ErrorResponse.cpp)
	target_include_directories(RenderProgressTests PRIVATE
		${CMAKE_CURRENT_LIST_DIR}/stubs ${CMAKE_CURRENT_LIST_DIR}/../../include)
	target_compile_definitions(RenderProgressTests PRIVATE DAZ_SDK_MAJOR_VERSION=6)
	target_link_libraries(RenderProgressTests PRIVATE Qt6::Core)
	add_test(NAME RenderProgressTests COMMAND RenderProgressTests)
elseif(DAZ_REQUIRE_QT_TESTS)
	message(FATAL_ERROR "Qt6 Core not found; required for AsyncLifecycleTests")
else()
	message(STATUS "Qt6 not found: skipping AsyncLifecycleTests")
endif()
