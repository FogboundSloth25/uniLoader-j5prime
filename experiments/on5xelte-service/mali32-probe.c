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
static PFNEGLGETPROCADDRESSPROC get_proc;

static void fail(const char *stage)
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

#define LOAD(type, name) type name = (type)symbol(#name)

int main(int argc, char **argv)
{
	if (sizeof(void *) != 4 || argc != 3 ||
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
		close(fd);
		if (ret < 0) {
			fprintf(stderr, "VERSION_CHECK: %s\n", strerror(saved_errno));
			fail("kbase-version-ioctl");
		}
		printf("KBASE_VERSION=%u.%u\n", version.major, version.minor);
		if (version.major != 11 || version.minor != 5)
			fail("kbase-version-negotiation");
		printf("MALI32_ABI_PASS\n");
		return 0;
	}
	mali = dlopen(argv[2], RTLD_NOW | RTLD_LOCAL);
	if (!mali) {
		fprintf(stderr, "dlopen: %s\n", dlerror());
		fail("bionic-load");
	}
	get_proc = (PFNEGLGETPROCADDRESSPROC)symbol("eglGetProcAddress");
	LOAD(PFNEGLGETDISPLAYPROC, eglGetDisplay);
	LOAD(PFNEGLINITIALIZEPROC, eglInitialize);
	LOAD(PFNEGLQUERYSTRINGPROC, eglQueryString);
	LOAD(PFNEGLGETERRORPROC, eglGetError);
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
	LOAD(PFNEGLCHOOSECONFIGPROC, eglChooseConfig);
	LOAD(PFNEGLBINDAPIPROC, eglBindAPI);
	LOAD(PFNEGLCREATECONTEXTPROC, eglCreateContext);
	LOAD(PFNEGLCREATEPBUFFERSURFACEPROC, eglCreatePbufferSurface);
	LOAD(PFNEGLMAKECURRENTPROC, eglMakeCurrent);
	LOAD(PFNEGLDESTROYSURFACEPROC, eglDestroySurface);
	LOAD(PFNEGLDESTROYCONTEXTPROC, eglDestroyContext);
	LOAD(PFNEGLTERMINATEPROC, eglTerminate);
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
	LOAD(PFNGLGETSTRINGPROC, glGetString);
	LOAD(PFNGLGETINTEGERVPROC, glGetIntegerv);
	LOAD(PFNGLGETERRORPROC, glGetError);
	const char *renderer = (const char *)glGetString(GL_RENDERER);
	const char *version = (const char *)glGetString(GL_VERSION);
	if (!renderer || !version)
		fail("gl-identification");
	printf("GL_RENDERER=%s\nGL_VERSION=%s\nGL_VENDOR=%s\n", renderer, version,
	       glGetString(GL_VENDOR));
	GLint gl_major = 0, gl_minor = 0;
	glGetIntegerv(GL_MAJOR_VERSION, &gl_major);
	glGetIntegerv(GL_MINOR_VERSION, &gl_minor);
	if (!strstr(renderer, "Mali") || !strstr(renderer, "T720") || gl_major < 3 ||
	    (gl_major == 3 && gl_minor < 1) || glGetError() != GL_NO_ERROR)
		fail("hardware-gles31");

	LOAD(PFNGLCLEARCOLORPROC, glClearColor);
	LOAD(PFNGLCLEARPROC, glClear);
	LOAD(PFNGLREADPIXELSPROC, glReadPixels);
	LOAD(PFNGLFINISHPROC, glFinish);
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
	LOAD(PFNGLCREATESHADERPROC, glCreateShader);
	LOAD(PFNGLSHADERSOURCEPROC, glShaderSource);
	LOAD(PFNGLCOMPILESHADERPROC, glCompileShader);
	LOAD(PFNGLGETSHADERIVPROC, glGetShaderiv);
	LOAD(PFNGLGETSHADERINFOLOGPROC, glGetShaderInfoLog);
	LOAD(PFNGLCREATEPROGRAMPROC, glCreateProgram);
	LOAD(PFNGLATTACHSHADERPROC, glAttachShader);
	LOAD(PFNGLLINKPROGRAMPROC, glLinkProgram);
	LOAD(PFNGLGETPROGRAMIVPROC, glGetProgramiv);
	LOAD(PFNGLGETPROGRAMINFOLOGPROC, glGetProgramInfoLog);
	LOAD(PFNGLUSEPROGRAMPROC, glUseProgram);
	LOAD(PFNGLGENBUFFERSPROC, glGenBuffers);
	LOAD(PFNGLBINDBUFFERPROC, glBindBuffer);
	LOAD(PFNGLBUFFERDATAPROC, glBufferData);
	LOAD(PFNGLBINDBUFFERBASEPROC, glBindBufferBase);
	LOAD(PFNGLDISPATCHCOMPUTEPROC, glDispatchCompute);
	LOAD(PFNGLMEMORYBARRIERPROC, glMemoryBarrier);
	LOAD(PFNGLMAPBUFFERRANGEPROC, glMapBufferRange);
	LOAD(PFNGLUNMAPBUFFERPROC, glUnmapBuffer);
	LOAD(PFNGLDELETEBUFFERSPROC, glDeleteBuffers);
	LOAD(PFNGLDELETEPROGRAMPROC, glDeleteProgram);
	LOAD(PFNGLDELETESHADERPROC, glDeleteShader);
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
