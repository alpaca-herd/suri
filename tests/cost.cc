// Read-only cost meter for the exact HarfBuzz revision pinned by Chrome 159.0.8154.112.
// Links the unmodified library. The internal header is used only to know where max_ops
// lives, so a message callback can READ it. Nothing ever writes a budget.
// Input: one text per line. Output: ok start_budget remaining glyphs shape_milliseconds
// cost FONT glyphs: shape each text only once, and print the final glyph ids behind these numbers.
#include "hb-buffer.hh"
#include <hb-ot.h>
#include <chrono>
#include <cstdio>
#include <iostream>
#include <string>

struct Seen { bool started; int start, last; };

static hb_bool_t observe(hb_buffer_t *buf, hb_font_t *, const char *msg, void *data) {
  auto *seen = static_cast<Seen *>(data);
  if (!seen->started) { seen->started = true; seen->start = buf->max_ops; }
  if (msg[0] == 'e' && msg[4] == 'l') seen->last = buf->max_ops;  // "end lookup"
  return true;
}

int main(int argc, char **argv) {
  const bool print = argc == 3 && std::string(argv[2]) == "glyphs";
  if (argc != 2 && !print) return 2;
  auto *blob = hb_blob_create_from_file_or_fail(argv[1]);
  if (!blob) return 3;
  auto *face = hb_face_create(blob, 0);
  auto *font = hb_font_create(face);
  hb_ot_font_set_funcs(font);
  const char *ot[] = {"ot", nullptr};
  for (std::string text; std::getline(std::cin, text);) {
    // Count with the callback, then time an undisturbed run of the same text.
    Seen seen{};
    for (int timed = 0; timed < (print ? 1 : 2); timed++) {
      auto *buf = hb_buffer_create();
      if (!timed) hb_buffer_set_message_func(buf, observe, &seen, nullptr);
      hb_buffer_add_utf8(buf, text.data(), (int)text.size(), 0, -1);
      hb_buffer_guess_segment_properties(buf);
      auto begin = std::chrono::steady_clock::now();
      bool ok = hb_shape_full(font, buf, nullptr, 0, ot);
      double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - begin).count();
      if (timed || print)
        std::printf("%d %d %d %u %.0f", int(ok && hb_buffer_allocation_successful(buf)),
                    seen.start, seen.last, hb_buffer_get_length(buf), ms);
      if (print) {
        unsigned n;
        auto *infos = hb_buffer_get_glyph_infos(buf, &n);
        for (unsigned i = 0; i < n; i++) std::printf(" %u", infos[i].codepoint);
      }
      if (timed || print) std::printf("\n");
      hb_buffer_destroy(buf);
    }
    std::fflush(stdout);
  }
}
