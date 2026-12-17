## Browser video inspection

Call the local-video MCP tool `record_localhost` to capture 15 seconds of `http://localhost:3000`. Pass the returned WebM path to Video Understanding's `get_metadata`, then pass its `source_ref` to `video_view`. Describe what you see in the footage without inferring behavior from application code.

Note that only OpenAI's 6.3 Astra can do this - since only it has the new native video capability. Claude should not attempt to do this itself. Instead it should call astra as a tool.