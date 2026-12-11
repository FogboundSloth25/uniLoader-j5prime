// SPDX-License-Identifier: GPL-2.0-only
/* Isolated Android/Bionic ARM32 probe. Never substitutes a GLES version. */
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl31.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

static void *mali;
static __typeof__(&eglGetProcAddress) get_proc;

static _Noreturn void fail(const char *stage)
{
	fprintf(stderr, "MALI32_FAIL stage=%s\n", stage);
	exit(1);
}

static void *symbol(const char *name)
{
	void *value = dlsym(mali, name);
	if (!value && get_proc)
		value = (void *)get_proc(name);
	if (!value) {
		fprintf(stderr, "Missing symbol: %s\n", name);
		fail("symbols");
	}
	return value;
}

#define LOAD(name) __typeof__(&name) name = symbol(#name)

static uint64_t little_value(const uint8_t *data, size_t size)
{
	uint64_t value = 0;
	for (size_t i = 0; i < size; i++)
		value |= (uint64_t)data[i] << (i * 8);
	return value;
}

static void gpu_properties(int fd)
{
	struct set_flags { uint32_t flags; } flags = { 1u << 1 };
	struct get_props { uint64_t buffer; uint32_t size, flags; } props = { 0 };
	_Static_assert(sizeof(flags) == 4, "SET_FLAGS layout");
	_Static_assert(sizeof(props) == 16, "GPUPROPS compat layout");
	/* Monitor context explicitly disables GPU job submission for this gate. */
	if (ioctl(fd, _IOW(0x80, 1, struct set_flags), &flags) < 0)
		fail("kbase-monitor-context");
	int size = ioctl(fd, _IOW(0x80, 3, struct get_props), &props);
	if (size <= 0 || size > 65536)
		fail("kbase-props-size");
	uint8_t *data = calloc((size_t)size, 1);
	if (!data)
		fail("kbase-props-memory");
	props.buffer = (uintptr_t)data;
	props.size = (uint32_t)size;
	int received = ioctl(fd, _IOW(0x80, 3, struct get_props), &props);
	if (received != size)
		fail("kbase-props-read");
	uint64_t product = 0, raw_id = 0, core_texture = 0, raw_texture = 0;
	unsigned seen = 0;
	for (size_t at = 0; at < (size_t)size;) {
		if ((size_t)size - at < 4)
			fail("kbase-props-key-bounds");
		uint32_t key = (uint32_t)little_value(data + at, 4);
		size_t bytes = (size_t)1 << (key & 3);
		uint32_t id = key >> 2;
		at += 4;
		if (bytes > (size_t)size - at)
			fail("kbase-props-value-bounds");
		uint64_t value = little_value(data + at, bytes);
		at += bytes;
		switch (id) {
		case 1: product = value; seen |= 1; break;
		case 55: raw_id = value; seen |= 2; break;
		case 80: core_texture = value; seen |= 4; break;
		case 81: raw_texture = value; seen |= 8; break;
		default: break;
		}
	}
	free(data);
	printf("KBASE_PROPERTIES product=0x%llx raw_gpu_id=0x%llx texture3=0x%llx raw_texture3=0x%llx\n",
	       (unsigned long long)product, (unsigned long long)raw_id,
	       (unsigned long long)core_texture, (unsigned long long)raw_texture);
	if (seen != 15 || product != 0x720 || (raw_id >> 16) != 0x720 ||
	    core_texture != raw_texture)
		fail("kbase-t720-properties");
	puts("MALI32_PROPERTIES_PASS no_gpu_jobs_submitted=1");
}

int main(int argc, char **argv)
{
#ifdef VTEST_TRANSPORT_PROBE
	const size_t expected_pointer_bytes = 8;
#else
	const size_t expected_pointer_bytes = 4;
#endif
	if (sizeof(void *) != expected_pointer_bytes || argc != 3 ||
	    (strcmp(argv[1], "--abi") && strcmp(argv[1], "--load") && strcmp(argv[1], "--render"))) {
		fprintf(stderr, "Usage (ARM32 only): %s --abi /dev/mali0 | --load|--render /absolute/libGLES_mali.so\n", argv[0]);
		return 2;
	}
	if (argv[2][0] != '/')
		return 2;
	setvbuf(stdout, NULL, _IONBF, 0);
	printf("MALI32_START pointer_bits=%zu\n", sizeof(void *) * 8);
	if (!strcmp(argv[1], "--abi")) {
		/* OEM r22p0 mali_kbase_ioctl.h: KBASE_IOCTL_VERSION_CHECK, UK11.5.
		 * This checks compat/UAPI only, not GPU submission or rendering. */
		struct version_check { uint16_t major, minor; } version = { 11, 5 };
		_Static_assert(sizeof(version) == 4, "kbase VERSION_CHECK layout");
		int fd = open(argv[2], O_RDWR | O_CLOEXEC);
		if (fd < 0) {
			fprintf(stderr, "open: %s\n", strerror(errno));
			fail("kbase-open");
		}
		int ret = ioctl(fd, _IOWR(0x80, 0, struct version_check), &version);
		int saved_errno = errno;
		if (ret < 0) {
			close(fd);
			fprintf(stderr, "VERSION_CHECK: %s\n", strerror(saved_errno));
			fail("kbase-version-ioctl");
		}
		printf("KBASE_VERSION=%u.%u\n", version.major, version.minor);
		if (version.major != 11 || version.minor != 5)
			fail("kbase-version-negotiation");
		gpu_properties(fd);
		close(fd);
		printf("MALI32_ABI_PASS\n");
		return 0;
	}
	mali = dlopen(argv[2], RTLD_NOW | RTLD_LOCAL);
	if (!mali) {
		fprintf(stderr, "dlopen: %s\n", dlerror());
		fail("bionic-load");
	}
	get_proc = symbol("eglGetProcAddress");
	LOAD(eglGetDisplay);
	LOAD(eglInitialize);
	LOAD(eglQueryString);
	LOAD(eglGetError);
	printf("MALI32_LOADED\n");
	if (!strcmp(argv[1], "--load")) {
		dlclose(mali);
		return 0;
	}

	EGLDisplay display = eglGetDisplay(EGL_DEFAULT_DISPLAY);
	EGLint major, minor;
	if (display == EGL_NO_DISPLAY || !eglInitialize(display, &major, &minor)) {
		fprintf(stderr, "eglInitialize error=0x%x\n", eglGetError());
		fail("egl-initialize");
	}
	printf("EGL_VENDOR=%s\nEGL_VERSION=%s\nEGL_EXTENSIONS=%s\n",
	       eglQueryString(display, EGL_VENDOR), eglQueryString(display, EGL_VERSION),
	       eglQueryString(display, EGL_EXTENSIONS));
	LOAD(eglChooseConfig);
	LOAD(eglBindAPI);
	LOAD(eglCreateContext);
	LOAD(eglCreatePbufferSurface);
	LOAD(eglMakeCurrent);
	LOAD(eglDestroySurface);
	LOAD(eglDestroyContext);
	LOAD(eglTerminate);
	EGLint config_attrs[] = { EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
		EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT_KHR,
		EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8,
		EGL_ALPHA_SIZE, 8, EGL_NONE };
	EGLConfig config;
	EGLint count;
	if (!eglBindAPI(EGL_OPENGL_ES_API) ||
	    !eglChooseConfig(display, config_attrs, &config, 1, &count) || count != 1)
		fail("egl-config");
	EGLint context_attrs[] = { EGL_CONTEXT_MAJOR_VERSION_KHR, 3,
		EGL_CONTEXT_MINOR_VERSION_KHR, 1, EGL_NONE };
	EGLContext context = eglCreateContext(display, config, EGL_NO_CONTEXT, context_attrs);
	if (context == EGL_NO_CONTEXT)
		fail("gles31-context");
	EGLint surface_attrs[] = { EGL_WIDTH, 64, EGL_HEIGHT, 64, EGL_NONE };
	EGLSurface surface = eglCreatePbufferSurface(display, config, surface_attrs);
	if (surface == EGL_NO_SURFACE || !eglMakeCurrent(display, surface, surface, context))
		fail("egl-pbuffer");
	LOAD(glGetString);
	LOAD(glGetIntegerv);
	LOAD(glGetError);
	const char *renderer = (const char *)glGetString(GL_RENDERER);
	const char *version = (const char *)glGetString(GL_VERSION);
	if (!renderer || !version)
		fail("gl-identification");
	printf("GL_RENDERER=%s\nGL_VERSION=%s\nGL_VENDOR=%s\n", renderer, version,
	       glGetString(GL_VENDOR));
	GLint gl_major = 0, gl_minor = 0;
	glGetIntegerv(GL_MAJOR_VERSION, &gl_major);
	glGetIntegerv(GL_MINOR_VERSION, &gl_minor);
#ifdef VTEST_TRANSPORT_PROBE
	/* Software fixture only: proves ARM64->ARM32 command transport, not Mali. */
	int renderer_matches = strstr(renderer, "virgl") != NULL;
#else
	int renderer_matches = strstr(renderer, "Mali") && strstr(renderer, "T720");
#endif
	if (!renderer_matches || gl_major < 3 ||
	    (gl_major == 3 && gl_minor < 1) || glGetError() != GL_NO_ERROR)
		fail("hardware-gles31");

	LOAD(glClearColor);
	LOAD(glClear);
	LOAD(glReadPixels);
	LOAD(glFinish);
	glClearColor(.2f, .4f, .6f, 1.f);
	glClear(GL_COLOR_BUFFER_BIT);
	glFinish();
	uint8_t pixel[4] = { 0 };
	glReadPixels(32, 32, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixel);
	const int expected[4] = { 51, 102, 153, 255 };
	for (unsigned i = 0; i < 4; ++i)
		if (abs((int)pixel[i] - expected[i]) > 1)
			fail("pixel-readback");
	if (glGetError() != GL_NO_ERROR)
		fail("pixel-gl-error");
	printf("MALI32_PIXELS_PASS rgba=%u,%u,%u,%u\n", pixel[0], pixel[1], pixel[2], pixel[3]);

	/* A real ES 3.1 compute/SSBO operation, beyond a version string. */
	LOAD(glCreateShader);
	LOAD(glShaderSource);
	LOAD(glCompileShader);
	LOAD(glGetShaderiv);
	LOAD(glGetShaderInfoLog);
	LOAD(glCreateProgram);
	LOAD(glAttachShader);
	LOAD(glLinkProgram);
	LOAD(glGetProgramiv);
	LOAD(glGetProgramInfoLog);
	LOAD(glUseProgram);
	LOAD(glGenBuffers);
	LOAD(glBindBuffer);
	LOAD(glBufferData);
	LOAD(glBindBufferBase);
	LOAD(glDispatchCompute);
	LOAD(glMemoryBarrier);
	LOAD(glMapBufferRange);
	LOAD(glUnmapBuffer);
	LOAD(glDeleteBuffers);
	LOAD(glDeleteProgram);
	LOAD(glDeleteShader);
	const char *source = "#version 310 es\nlayout(local_size_x=1) in;\n"
		"layout(std430,binding=0) buffer Result { uint value; };\n"
		"void main() { value=0x7570u; }\n";
	GLuint shader = glCreateShader(GL_COMPUTE_SHADER);
	glShaderSource(shader, 1, &source, NULL);
	glCompileShader(shader);
	GLint ok = 0;
	char log[2048] = { 0 };
	glGetShaderiv(shader, GL_COMPILE_STATUS, &ok);
	if (!ok) {
		glGetShaderInfoLog(shader, sizeof(log), NULL, log);
		fprintf(stderr, "%s\n", log);
		fail("compute-compile");
	}
	GLuint program = glCreateProgram();
	glAttachShader(program, shader);
	glLinkProgram(program);
	glGetProgramiv(program, GL_LINK_STATUS, &ok);
	if (!ok) {
		glGetProgramInfoLog(program, sizeof(log), NULL, log);
		fprintf(stderr, "%s\n", log);
		fail("compute-link");
	}
	GLuint buffer;
	uint32_t initial = 0;
	glGenBuffers(1, &buffer);
	glBindBuffer(GL_SHADER_STORAGE_BUFFER, buffer);
	glBufferData(GL_SHADER_STORAGE_BUFFER, sizeof(initial), &initial, GL_DYNAMIC_READ);
	glBindBufferBase(GL_SHADER_STORAGE_BUFFER, 0, buffer);
	glUseProgram(program);
	glDispatchCompute(1, 1, 1);
	glMemoryBarrier(GL_BUFFER_UPDATE_BARRIER_BIT);
	glFinish();
	const uint32_t *result = glMapBufferRange(GL_SHADER_STORAGE_BUFFER, 0,
		 sizeof(initial), GL_MAP_READ_BIT);
	if (!result || *result != 0x7570 || glGetError() != GL_NO_ERROR)
		fail("compute-readback");
	printf("MALI32_COMPUTE_PASS value=0x%x\n", *result);
	if (!glUnmapBuffer(GL_SHADER_STORAGE_BUFFER))
		fail("compute-unmap");
	glDeleteBuffers(1, &buffer);
	glDeleteProgram(program);
	glDeleteShader(shader);
	eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
	eglDestroySurface(display, surface);
	eglDestroyContext(display, context);
	eglTerminate(display);
	dlclose(mali);
	printf("MALI32_RENDER_PASS\n");
	return 0;
}
