Crowd placement
===============

Offline math for placing background figures: depth-of-field focus zones,
seeded Poisson-disk scatter and camera-facing yaw. Nothing here talks to
DAZ Studio; it returns ground points ``(x, z)`` and yaw angles.

.. code-block:: python

   from dazpy import crowd
   from dazpy.math3 import Vec3

   zones = crowd.focus_zones(Vec3(0, 160, 1000), Vec3(0, 160, 0),
                             focal_length=85, f_stop=2.8, focal_distance=500)
   points = crowd.scatter(crowd.Region.box(-800, -2000, 800, 200), min_spacing=60,
                          seed=7, density=0.4,
                          keep_out=[crowd.KeepOut((0, 0), 120)])
   sharp, blurred = zones.split(points)   # real figures / billboard cards
   yaws = [crowd.clamped_yaw(p, (0, 1000), base_heading=0.0) for p in blurred]

:func:`~dazpy.crowd.focus_zones` uses
:func:`~dazpy.shot_library.depth_of_field_limits`, so its sharp range matches
the shot library's focus tools.

.. automodule:: dazpy.crowd
   :members:
