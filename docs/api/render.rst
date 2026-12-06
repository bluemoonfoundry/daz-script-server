Render Settings
===============

.. autoclass:: dazpy.DazRenderSettings
   :members:
   :undoc-members:
   :show-inheritance:

Render results
--------------

.. autoclass:: dazpy.RenderResult
   :members:

Render culling
--------------

:meth:`dazpy.DazScene.cull_offscreen` hides, for one render, every mesh or
instance whose world bounding box lies entirely outside the camera's view;
:meth:`dazpy.DazScene.restore_culled` shows them again.

.. autoclass:: dazpy.CullResult
   :members:
