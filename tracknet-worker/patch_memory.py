"""Apply a bounded-memory median-background patch to upstream TrackNetV3.

Only the concat background mode is changed. Other modes retain the upstream
implementation exactly. The patch is deliberately strict: if upstream source
structure changes, the image build fails rather than silently skipping it.
"""
from pathlib import Path
import sys

path = Path(sys.argv[1])
source = path.read_text(encoding="utf-8")

original_def = "    def __gen_median__(self, max_sample_num, video_range):"
renamed_def = "    def __gen_median_original__(self, max_sample_num, video_range):"

if "def __gen_median_original__(" in source and "V3R_LOW_MEMORY_MEDIAN" in source:
    print(f"Already patched: {path}")
    raise SystemExit(0)

if source.count(original_def) != 1:
    raise SystemExit(
        "Expected exactly one upstream __gen_median__ method; "
        "source was not modified."
    )

replacement = '''    def __gen_median__(self, max_sample_num, video_range):
        """Generate the background median with bounded memory for concat mode."""
        if self.bg_mode != "concat":
            return self.__gen_median_original__(max_sample_num, video_range)

        print('Generate median image... [V3R_LOW_MEMORY_MEDIAN]')
        if video_range is None:
            start_frame, end_frame = 0, self.video_len
        else:
            start_frame = max(0, video_range[0] * self.fps)
            end_frame = min(video_range[1] * self.fps, self.video_len)

        video_seg_len = end_frame - start_frame
        sample_step = (
            video_seg_len // max_sample_num
            if video_seg_len > max_sample_num
            else 1
        )

        frame_list = []
        for frame_id in range(start_frame, end_frame, sample_step):
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, frame_id)
            success, frame = self.cap.read()
            if not success:
                break

            # OpenCV supplies BGR; TrackNet's concat path expects RGB.
            rgb = frame[..., ::-1]
            resized = Image.fromarray(rgb).resize((self.WIDTH, self.HEIGHT))
            frame_list.append(np.asarray(resized, dtype=np.uint8))

        if not frame_list:
            raise RuntimeError("Unable to sample frames for median background")

        median = np.median(np.stack(frame_list, axis=0), axis=0)
        median = median.astype(np.uint8)
        median = np.moveaxis(median, -1, 0)
        print('Median image generated.')
        return median

    def __gen_median_original__(self, max_sample_num, video_range):'''

source = source.replace(original_def, replacement, 1)
path.write_text(source, encoding="utf-8")
print(f"Patched {path}: low-memory median for concat mode only")
