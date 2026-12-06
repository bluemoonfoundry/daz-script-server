Crowds
======

Crowd placement
---------------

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

Impostors
---------

Billboard cards and Iray impostor bakes: :func:`~dazpy.impostor.bake_impostor`
renders a node on a transparent background from one or more angles, and
:func:`~dazpy.impostor.create_billboard` makes a one-face card (feet at its
origin, facing +Z) with a native Iray Uber material showing a tile.

.. code-block:: python

   from dazpy import DazClient, impostor

   client = DazClient()
   bake = impostor.bake_impostor(client, "Extra 1", "C:/renders/impostors",
                                 angles=4, make_cards=True)
   print(bake.tiles)    # tile image path by angle

.. automodule:: dazpy.impostor
   :members:

Instanced crowds
----------------

:func:`~dazpy.crowd_scene.build_instanced_crowd` places
:class:`~dazpy.crowd_scene.CrowdMember` positions with one
``DzInstanceGroupNode`` per distinct source (a baked card or a low-poly
figure); :func:`~dazpy.crowd_scene.orient_crowd` turns cards and instances to
face the camera around Y, and :func:`~dazpy.crowd_scene.remove_crowd` removes
the crowd.

.. code-block:: python

   from dazpy import crowd_scene

   members = [crowd_scene.CrowdMember(x, z) for x, z in blurred]
   crowd_scene.build_instanced_crowd(client, ["Extra 1 card"], members,
                                     label="Crowd", yaw_jitter_deg=10)
   crowd_scene.orient_crowd(client, "Crowd", camera_xz=(0, 1000))

.. automodule:: dazpy.crowd_scene
   :members:
