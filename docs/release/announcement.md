# Cassette 0.1.0: train a language model where it sits on an external drive

Cassette 0.1.0 is out: https://github.com/recluse-studio/cassette/releases/tag/v0.1.0

Cassette downloads a small language model from Ollama straight to an external drive on an Apple
Silicon Mac. It runs the model from the drive, fine-tunes it there, and serves the result back to
the Ollama app. The model never lands on the Mac's internal disk.

What I measured on a MacBook Air (M4, 24 GB) with a LaCie USB-C drive:

- SmolLM 135M (full precision, from Ollama) trained on 250 Dolly 15k examples. Its loss on 50
  held-out examples fell from 2.986 to 2.415, and every one of the 50 improved.
- Stopping training halfway with Ctrl-C and resuming gives exactly the same trained weights as a
  run that was never stopped.
- Nothing model-sized was written to the internal disk.

It is one Python process on MLX. It is tested only on small models and only with Ollama; the README
lists what is not included. The quick start takes about twenty minutes from a clean Mac account,
including ten minutes of training.

Apache-2.0. Issues and reproductions welcome.
