# Badminton AI Coach V3 Development

This branch is isolated from `main` (V2.9b). Cloud calls are deliberately disabled in the frontend until the V3 implementation is reviewed and end-to-end tested.

## Current V3 work

- Camera device selection when the browser exposes multiple physical lenses.
- Native camera zoom controls when the device exposes zoom capabilities.
- Microphone audio capture for the original camera recording and cloned audio in the AI-overlay recording.
- MediaPipe Full pose model configured for up to four people.
- Singles/doubles player capacity follows the selected match format.
- Court-calibrated player position heatmap with per-player filtering.
- Post-match player distance and court occupancy summaries.
- TrackNet shuttle result now includes source video width and height.
- Post-match 2D court-plane shuttle speed estimate and experimental trajectory-pattern labels.
- Experimental live shuttle speed preview from the browser candidate detector.
- GitHub Actions syntax checks for the frontend module, API and worker.

## Important measurement limitations

1. A browser can only select a physical ultrawide lens if the phone exposes it as a separate camera device. Digital zoom is not a substitute for a 0.6x lens.
2. MediaPipe pose detection is not a dedicated identity-recognition system. Four simultaneous poses and stable P1-P4 identities must be validated on real doubles footage.
3. Court heatmaps and distance estimates require a fixed camera and four-corner calibration. Camera movement invalidates the mapping.
4. The browser live shuttle detector is a brightness/motion heuristic. Its speed preview is experimental and must not be treated as a validated smash-speed reading.
5. Post-match shuttle speed is estimated from 2D court-plane displacement between TrackNet detections. Shuttle height, perspective, occlusion, motion blur and tracking jumps can create large errors.
6. Shot types are trajectory-pattern candidates only. A racket detector, contact event model and shuttle-height/3D trajectory model are not yet implemented. Candidate labels must not be presented as verified strokes.
7. The AI analysis pipeline still needs end-to-end testing with representative singles and doubles videos, including longer phone recordings.

## Before any cloud deployment

- Review the V3 API and worker changes together.
- Build and test the API and worker images locally or in a non-production environment.
- Validate upload, job completion, result verification and cleanup behaviour.
- Test audio in both original and AI-overlay MP4 exports.
- Test four-player identity stability and calibrated heatmaps on real court footage.
- Validate speed estimates against an independent measurement method before presenting them as performance metrics.
- Only then enable the V3 frontend cloud integration and deploy to a separate V3 Cloud Run service/job. Do not overwrite V2.9b during testing.
